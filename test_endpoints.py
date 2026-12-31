"""Runpod local SDK scenarios, executed inside the worker image.
- Normal: --test_input executes a graph and saves a PNG.
- Normal: /run acknowledges the job with a simulated ID.
- Normal: /runsync executes an API graph and returns its saved file.
- Edge: two requests sharing an output_id save distinct files under that directory.
- Edge: /runsync reports a missing reference image as a failed job.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import requests
from PIL import Image

API = "http://127.0.0.1:8000"
WORKER = [sys.executable, "worker.py"]
JOB = {"input": {
    "images": ["source.png"],
    "workflow": {
        "1": {"class_type": "LoadImage", "inputs": {"image": "source.png"}},
        "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "copy"}},
    },
}}


def volume(root):
    (root / "models").mkdir()
    (root / "inputs").mkdir()
    Image.new("RGB", (64, 64), "red").save(root / "inputs/source.png")
    return {**os.environ, "RUNPOD_VOLUME": str(root), "COMFYUI_FORCE_CPU": "1"}


class LocalCLI(unittest.TestCase):
    def test_inline(self):
        """Normal: --test_input with a LoadImage graph should exit successfully and save one PNG."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run([*WORKER, "--test_input", json.dumps(JOB)], env=volume(root),
                           check=True, timeout=300)
            self.assertEqual(len(list((root / "outputs").glob("*/*.png"))), 1)


class LocalAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        api = subprocess.Popen([*WORKER, "--rp_serve_api", "--rp_api_host", "127.0.0.1"],
                               env=volume(cls.root))
        cls.addClassCleanup(api.wait, timeout=30)
        cls.addClassCleanup(api.terminate)
        deadline = time.monotonic() + 270
        while time.monotonic() < deadline:
            if api.poll() is not None:
                raise RuntimeError(f"Worker exited during startup ({api.returncode})")
            try:
                if requests.get(f"{API}/openapi.json", timeout=2).ok:
                    return
            except requests.RequestException:
                pass
            time.sleep(1)
        raise TimeoutError("Local Runpod API did not start")

    def post(self, route, job):
        response = requests.post(f"{API}/{route}", json=job, timeout=60)
        response.raise_for_status()
        return response.json()

    def test_run(self):
        """Normal: /run with a valid job should return an ID without executing locally."""
        before = set((self.root / "outputs").iterdir())
        result = self.post("run", JOB)
        self.assertTrue(result["id"])
        self.assertEqual(result["status"], "IN_PROGRESS")
        self.assertEqual(set((self.root / "outputs").iterdir()), before)

    def test_runsync(self):
        """Normal: /runsync should complete the copy and report the correct PNG path and size."""
        result = self.post("runsync", JOB)
        self.assertEqual(result["status"], "COMPLETED", result)
        output = result["output"]
        [file] = output["files"]
        path = Path(file["path"])
        self.assertEqual(path.parent, self.root / "outputs" / output["prompt_id"])
        self.assertEqual(file["bytes"], path.stat().st_size)
        with Image.open(path) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))

    def test_output_id(self):
        """Edge: repeat the same output_id and expect separate prompts and files in one directory."""
        job = {"input": {**JOB["input"], "output_id": "request_42-a"}}
        outputs = [self.post("runsync", job)["output"] for _ in range(2)]
        self.assertEqual(len({out["prompt_id"] for out in outputs}), 2)
        paths = {Path(out["files"][0]["path"]) for out in outputs}
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertEqual(path.parent, self.root / "outputs/request_42-a")
            self.assertTrue(path.is_file())

    def test_runsync_failure(self):
        """Edge: I2I without images should return FAILED and explain the missing input."""
        result = self.post("runsync", {"input": {"workflow": "flux2-klein-9b-i2i", "prompt": "edit"}})
        self.assertEqual(result["status"], "FAILED", result)
        self.assertIn("images", result["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
