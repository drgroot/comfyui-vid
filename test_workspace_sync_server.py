import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import urlopen

import workspace_sync_server as sync


class ModelVolumeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.models = self.root / "ComfyUI" / "models"
        self.volume = self.root / "workspace" / "models"
        self.volume.mkdir(parents=True)
        patcher = patch.multiple(sync, MODELS_DIR=self.models, VOLUME_DIR=self.volume)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add_model(self, relative_path):
        source = self.volume / relative_path
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"volume weights")
        return source

    def test_entrypoint_links_models_with_the_api_disabled(self):
        relative_path = "diffusion_models/nested/Krea 2.safetensors"
        source = self.add_model(relative_path)
        existing = self.models / "vae" / "existing.safetensors"
        existing.parent.mkdir(parents=True)
        (self.models.parent / "main.py").write_text("import sys\nassert '--cpu' in sys.argv\n")
        existing.write_bytes(b"local weights")
        self.add_model("vae/existing.safetensors")
        entrypoint = Path(__file__).with_name("entrypoint.sh")
        env = {
            **os.environ,
            "COMFYUI_DIR": str(self.models.parent),
            "WORKSPACE_S3_DIR": str(self.volume),
            "COMFYUI_SYNC_SERVER_ENABLED": "0",
            "COMFYUI_FORCE_CPU": "1",
            "COMFYUI_USE_SAGE_ATTENTION": "0",
        }
        subprocess.run(["bash", str(entrypoint)], env=env, check=True, timeout=10)
        self.assertEqual((self.models / relative_path).readlink(), source)
        self.assertEqual(existing.read_bytes(), b"local weights")

    def test_availability_api_links_new_models_and_reports_missing_files(self):
        relative_path = "loras/character.safetensors"
        source = self.add_model(relative_path)
        missing = "vae/missing.safetensors"
        with sync.ThreadingHTTPServer(("127.0.0.1", 0), sync.SyncRequestHandler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_port}"
                query = urlencode([("files", relative_path), ("files", missing), ("files", relative_path)])
                with urlopen(f"{base}/?{query}", timeout=5) as response:
                    self.assertEqual(response.status, 207)
                    results = json.load(response)["results"]
                self.assertEqual([(r["file"], r["status"]) for r in results], [
                    (relative_path, "linked"), (missing, "error"),
                ])
                self.assertEqual((self.models / relative_path).readlink(), source)
                with urlopen(f"{base}/status", timeout=5) as response:
                    self.assertTrue(json.load(response)["volume_available"])
            finally:
                server.shutdown()
                thread.join()

    def test_rejects_paths_outside_the_models_directory_and_volume(self):
        outside = self.root / "outside.safetensors"
        outside.touch()
        (self.volume / "escape.safetensors").symlink_to(outside)
        self.add_model("loras/model.safetensors")
        self.models.mkdir(parents=True)
        (self.models / "loras").symlink_to(self.root, target_is_directory=True)
        for path in ("../outside.safetensors", "escape.safetensors", "loras/model.safetensors"):
            with self.subTest(path=path):
                self.assertEqual(sync._model_result(path)["status"], "error")
        self.assertFalse((self.root / "model.safetensors").exists())


if __name__ == "__main__":
    unittest.main()
