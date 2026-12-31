"""Scenarios:
- Normal: validate every preset against the installed ComfyUI without loading weights.
- Normal: run API JSON through the worker and produce one PNG and an MP4 on CPU.
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path

from runpod.serverless.modules.rp_job import run_job
from PIL import Image

import worker
from workflows import MODELS, PRESETS, preset


def validate_presets(root, comfy):
    """Normal: supply placeholder model files and reference images, expect zero validation errors."""
    locations = {"unet": "diffusion_models", "clip": "text_encoders", "vae": "vae",
                 "audio_vae": "vae", "edit_lora": "loras"}
    for files in MODELS.values():
        for key, filename in files.items():
            path = root / "models" / locations[key] / filename
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()
    sys.path.insert(0, comfy)
    sys.argv = ["main.py", "--cpu", "--offline", "--disable-all-custom-nodes",
                "--base-directory", str(root)]
    import main
    import execution

    loop, _, _ = main.start_comfyui()
    for name, (family, mode) in PRESETS.items():
        count = 0 if mode.startswith("t") else 1 if family == "ltx2.5" else 2
        graph, _ = preset({"workflow": name, "prompt": "a red kite"}, ["kite.png"] * count)
        valid, error, outputs, errors = loop.run_until_complete(execution.validate_prompt(name, graph, None))
        if not valid or errors or len(outputs) != 1:
            raise RuntimeError(f"{name}: {error}, {errors}")
        print(f"Validated {name}")


def custom_workflow(root, comfy):
    """Normal: a volume image through two save nodes must create a PNG and playable video."""
    worker.VOLUME = root
    worker.INPUTS = root / "staging"
    server = worker.start_comfy(comfy, cpu=True)
    initial = set(worker.INPUTS.iterdir())
    try:
        graph = {
            "1": {"class_type": "LoadImage", "inputs": {"image": "kite.png"}},
            "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "test"}},
            "3": {"class_type": "CreateVideo", "inputs": {"images": ["1", 0], "fps": 24}},
            "4": {"class_type": "SaveVideo", "inputs": {
                "video": ["3", 0], "filename_prefix": "test", "format": "mp4", "format.codec": "auto"}},
        }
        job = {"id": "smoke", "input": {"workflow": graph, "images": ["kite.png"]}}
        result = asyncio.run(run_job(worker.handler, job))
        assert "error" not in result, result
        files = {Path(f["path"]).suffix: f for f in result["output"]["files"]}
        assert files.keys() == {".png", ".mp4"} and all(f["bytes"] for f in files.values()), result
        import av
        with av.open(files[".mp4"]["path"]) as video:
            assert next(video.decode(video=0)).width == 64
        assert set(worker.INPUTS.iterdir()) == initial
        print("Custom API workflow passed")
    finally:
        server.terminate()
        server.wait(timeout=30)


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "models").mkdir()
    (root / "inputs").mkdir()
    Image.new("RGB", (64, 64), "red").save(root / "inputs/kite.png")
    (root / "input").symlink_to(root / "inputs")
    comfy = os.getenv("COMFYUI_DIR", "/ComfyUI")
    validate_presets(root, comfy)
    custom_workflow(root, comfy)
