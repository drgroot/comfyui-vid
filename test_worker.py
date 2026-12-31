"""Scenarios:
- Normal: multiple reference images, one latent, one save and ordered LoRAs.
- Normal: mounted API JSON and inline base64 are bound by image name.
- Edge: malformed jobs fail before submission and release staged inputs.
- Edge: a stalled prompt is canceled by ID and its worker recycled.
- Edge: execution errors surface instead of reporting an empty success.
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import worker
from workflows import preset


class WorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for subdir in ("inputs", "workflows", "staging"):
            (self.root / subdir).mkdir()
        for name, path in (("VOLUME", self.root), ("INPUTS", self.root / "staging")):
            swap = patch.object(worker, name, path)
            swap.start()
            self.addCleanup(swap.stop)

    def test_references(self):
        """Normal: two FLUX references and two LoRAs should feed one batch and one save."""
        graph, seed = preset({"workflow": "flux2-klein-9b-i2i", "seed": 0, "prompt": "join",
                              "loras": [{"name": "a"}, {"name": "b", "strength": 0.5}],
                              "models": {"unet": "custom.safetensors"}}, ["a.png", "b.png"])

        def nodes(kind):
            return [n["inputs"] for n in graph.values() if n["class_type"] == kind]

        self.assertEqual(seed, 0)
        self.assertEqual(nodes("UNETLoader")[0]["unet_name"], "custom.safetensors")
        self.assertEqual([n["image"] for n in nodes("LoadImage")], ["a.png", "b.png"])
        self.assertEqual(len(nodes("VAEEncode")), 2)
        self.assertEqual([n["strength_model"] for n in nodes("LoraLoaderModelOnly")], [1, 0.5])
        self.assertEqual(nodes("EmptyFlux2LatentImage")[0]["batch_size"], 1)
        self.assertEqual(len(nodes("SaveImage")), 1)

    def test_saved_graph(self):
        """Normal: a mounted prompt wrapper and inline data should resolve to job-local paths."""
        graph = {"1": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
                 "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "a"}}}
        (self.root / "workflows/example.json").write_text(json.dumps({"prompt": graph}))
        paths = worker.stage_images([{"name": "a.png", "image": "data:image/png;base64,YQ=="}], worker.INPUTS)
        prepared, seed = worker.prepare({"workflow": "example.json"}, paths, "job")
        self.assertIsNone(seed)
        self.assertEqual((self.root / prepared["1"]["inputs"]["image"]).read_bytes(), b"a")
        self.assertEqual(prepared["2"]["inputs"]["filename_prefix"], "job/a")

    @patch("worker.logging.exception")
    @patch("worker.execute")
    def test_bad_jobs(self, execute, log):
        """Edge: invalid graphs, image counts, file paths and frame grids must fail locally."""
        (self.root / "inputs/a.png").write_bytes(b"a")
        for data in [
            {"workflow": "krea2-i2i", "prompt": "edit"},
            {"workflow": "ltx2.5-i2v", "prompt": "animate", "images": ["a.png"], "frames": 48},
            {"workflow": "minimaxh3-t2v", "prompt": "go", "frames": 121},
            {"workflow": "moss-t2i", "prompt": "draw", "images": ["a.png"]},
            {"workflow": "../example.json"},
            {"workflow": {"nodes": [], "links": []}},
            {"workflow": "flux2-klein-9b-i2i", "images": ["../a.png"]},
        ]:
            with self.subTest(data=data):
                self.assertIn("error", worker.handler({"input": data}))
                self.assertFalse(list(worker.INPUTS.iterdir()))
        execute.assert_not_called()

    @patch("worker.TIMEOUT", 0)
    @patch("worker.requests.post")
    def test_timeout(self, post):
        """Edge: immediate timeout must delete and interrupt just the queued prompt and recycle."""
        post.return_value.json.side_effect = lambda: {"prompt_id": post.call_args.kwargs["json"]["prompt_id"]}
        result = worker.handler({"input": {"workflow": "krea2-t2i", "prompt": "draw"}})
        self.assertTrue(result["refresh_worker"])
        calls = post.call_args_list
        job_id = calls[0].kwargs["json"]["prompt_id"]
        self.assertEqual(calls[1].kwargs["json"], {"delete": [job_id]})
        self.assertEqual(calls[2].kwargs["json"], {"prompt_id": job_id})

    def test_failure(self):
        """Edge: a sampler error in history should preserve the node name and message."""
        details = {"node_type": "KSampler", "exception_message": "out of memory"}
        with self.assertRaisesRegex(RuntimeError, "KSampler: out of memory"):
            worker.results({"status": {"messages": [["execution_error", details]]}}, "job")


if __name__ == "__main__":
    unittest.main()
