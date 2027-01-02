"""Runpod queue worker with one private, warm ComfyUI server per container."""

import base64
import copy
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import suppress
from pathlib import Path

import requests

from workflows import preset, relative_name

URL = "http://127.0.0.1:8188/api"
VOLUME = Path(os.getenv("RUNPOD_VOLUME", "/runpod-volume"))
TIMEOUT = int(os.getenv("COMFY_TIMEOUT", "1800"))


def volume_file(root, name):
    path = (root / relative_name(name)).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"File not found under {root}: {name}")
    return path


def stage_inputs(items, folder, audio):
    if not isinstance(items, list):
        raise ValueError("images must be an ordered array")
    if not isinstance(audio, list) or not all(isinstance(path, str) for path in audio):
        raise ValueError("audio must be an ordered array of volume filenames")
    paths = {}
    for i, item in enumerate(items + audio):
        if isinstance(item, str):
            item = {"name": item, "path": item}
        if not isinstance(item, dict) or set(item) not in ({"name", "image"}, {"name", "path"}):
            raise ValueError("Use a volume filename or {name, image} or {name, path}")
        name = relative_name(item["name"])
        if name in paths:
            raise ValueError(f"Duplicate input name: {name}")
        target = folder / f"{i}{Path(name).suffix}"
        if "path" in item:
            shutil.copyfile(volume_file(VOLUME / "inputs", item["path"]), target)
        else:
            encoded = item["image"]
            if not isinstance(encoded, str):
                raise ValueError("Expected a base64 image")
            if encoded.startswith("data:"):
                encoded = encoded.split(",", 1)[-1]
            target.write_bytes(base64.b64decode(encoded, validate=True))
        paths[name] = f"{folder.name}/{target.name}"
    return paths


def prepare(data, paths, job_id, output_id):
    workflow = data.get("workflow")
    seed = None
    if isinstance(workflow, str) and not workflow.endswith(".json"):
        graph, seed = preset(data, paths.values())
    else:
        if data.keys() - {"workflow", "images"}:
            raise ValueError("Set custom workflow parameters directly in the API graph")
        if isinstance(workflow, str):
            workflow = json.loads(volume_file(VOLUME / "workflows", workflow).read_text())
        if not isinstance(workflow, dict) or not workflow:
            raise ValueError("Supply workflow as a preset, .json filename or ComfyUI API graph")
        graph = copy.deepcopy(workflow.get("prompt", workflow))
        if not isinstance(graph, dict) or not graph:
            raise ValueError("Expected a ComfyUI API prompt")
        for node in graph.values():
            if (not isinstance(node, dict) or not isinstance(node.get("class_type"), str)
                    or not isinstance(node.get("inputs"), dict)):
                raise ValueError("Use ComfyUI Export (API) JSON with class_type and inputs")
            inputs = node["inputs"]
            field = {"LoadImage": "image", "LoadAudio": "audio"}.get(node["class_type"])
            if field and isinstance(inputs.get(field), str):
                name = inputs[field]
                if name not in paths:
                    raise ValueError(f"Missing staged input for {node['class_type']}: {name}")
                inputs[field] = paths[name]

    # Unique prefixes prevent reuse of cached save nodes and cross-job collisions.
    for node in graph.values():
        inputs = node["inputs"]
        if "filename_prefix" in inputs:
            prefix = relative_name(inputs["filename_prefix"])
            if output_id != job_id:
                prefix = f"{prefix}_{job_id}"
            inputs["filename_prefix"] = f"{output_id}/{prefix}"
    return graph, seed


def results(record, output_id):
    status = record["status"]
    if not status.get("completed") or status.get("status_str") != "success":
        for event, details in status.get("messages", []):
            if event in ("execution_error", "execution_interrupted"):
                raise RuntimeError(f"{event} at {details.get('node_type')}: {details.get('exception_message', '')}")
        raise RuntimeError("ComfyUI failed to complete the prompt")
    files = []
    for node, output in record["outputs"].items():
        for values in output.values():
            if not isinstance(values, list):
                continue
            for entry in values:
                if not isinstance(entry, dict) or entry.get("type") != "output" or "filename" not in entry:
                    continue
                root = VOLUME / "outputs"
                name = Path(entry.get("subfolder", "")) / entry["filename"]
                file = volume_file(root, str(name))
                if not file.is_relative_to(root.resolve() / output_id):
                    raise RuntimeError("Output outside job directory")
                files.append({"node": node, "path": str(file), "bytes": file.stat().st_size})
    if not files:
        raise RuntimeError("No saved output found. Include SaveImage, SaveVideo or SaveAudioAdvanced in the workflow.")
    return files


def execute(graph, job_id, output_id):
    try:
        response = requests.post(f"{URL}/prompt", json={"prompt_id": job_id, "prompt": graph}, timeout=60)
        if response.status_code == 400:
            raise ValueError(f"ComfyUI validation failed: {response.text[:3000]}")
        response.raise_for_status()
        submission = response.json()
        if submission.get("node_errors"):
            raise ValueError(f"Invalid output nodes: {str(submission['node_errors'])[:3000]}")
        if submission["prompt_id"] != job_id:
            raise RuntimeError("Unexpected ComfyUI prompt ID")
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            response = requests.get(f"{URL}/history/{job_id}", timeout=30)
            response.raise_for_status()
            record = response.json().get(job_id)
            if record is not None:
                return results(record, output_id)
            time.sleep(1)
        raise TimeoutError(f"ComfyUI exceeded {TIMEOUT} seconds")
    except Exception:
        for route, body in [("queue", {"delete": [job_id]}), ("interrupt", {"prompt_id": job_id})]:
            with suppress(requests.RequestException):
                requests.post(f"{URL}/{route}", json=body, timeout=5)
        raise
    finally:
        with suppress(requests.RequestException):
            requests.post(f"{URL}/history", json={"delete": [job_id]}, timeout=5)


def handler(job):
    data = job.get("input")
    if not isinstance(data, dict):
        return {"error": "Expected a JSON input object"}
    data = data.copy()
    job_id = str(uuid.uuid4())
    output_id = data.pop("output_id", job_id)
    if not isinstance(output_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", output_id):
        return {"error": "output_id must be 1-128 ASCII letters, digits, underscores or hyphens"}
    if (VOLUME / "outputs" / output_id).is_symlink():
        return {"error": "Output directory cannot be a symbolic link"}
    try:
        with tempfile.TemporaryDirectory(dir=INPUTS, prefix=job_id) as folder:
            audio = data.pop("audio", [])
            if audio and not isinstance(data.get("workflow"), dict):
                raise ValueError("Audio references require an inline API graph")
            paths = stage_inputs(data.get("images", []), Path(folder), audio)
            graph, seed = prepare(data, paths, job_id, output_id)
            files = execute(graph, job_id, output_id)
            result = {"prompt_id": job_id, "files": files}
            if seed is not None:
                result["seed"] = seed
            return result
    except (requests.RequestException, TimeoutError) as exc:
        return {"error": str(exc), "refresh_worker": True}
    except Exception as exc:
        logging.exception("Job %s failed", job_id)
        return {"error": str(exc)[:3500]}


INPUTS = Path("/tmp/comfy-input")


def start_comfy(directory="/ComfyUI", cpu=False):
    if not (VOLUME / "models").is_dir():
        raise RuntimeError(f"Mount the model volume at {VOLUME} with a models directory")
    INPUTS.mkdir(parents=True, exist_ok=True)
    (VOLUME / "outputs").mkdir(exist_ok=True)
    cmd = [sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188",
           "--disable-all-custom-nodes", "--whitelist-custom-nodes", "ComfyUI-Drama3",
           "--offline", "--disable-auto-launch",
           "--models-directory", str(VOLUME / "models"), "--input-directory", str(INPUTS),
           "--output-directory", str(VOLUME / "outputs")]
    if cpu:
        cmd.append("--cpu")
    process = subprocess.Popen(cmd, cwd=directory)
    try:
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError(f"ComfyUI exited with status {process.returncode}")
            with suppress(requests.RequestException):
                if requests.get(f"{URL}/system_stats", timeout=3).ok:
                    return process
            time.sleep(1)
        raise TimeoutError("ComfyUI did not start within 240 seconds")
    except BaseException:
        process.kill()
        process.wait()
        raise


if __name__ == "__main__":
    import runpod

    # Let Uvicorn and container shutdown unwind the ComfyUI cleanup below.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    server = start_comfy(os.getenv("COMFYUI_DIR", "/ComfyUI"), cpu=os.getenv("COMFYUI_FORCE_CPU") == "1")
    try:
        runpod.serverless.start({"handler": handler})
    finally:
        server.terminate()
        server.wait()
