"""Scenarios:
- Normal: an inline speech graph saves an MP3 under its request ID and reports the file.
- Normal: worker startup enables only the bundled Drama 3 custom node pack.
- Normal: multiple reference images, one latent, one save and ordered LoRAs.
- Normal: a preset saves in the requested directory while retaining its private prompt ID.
- Edge: unsafe output IDs and symbolic links fail before execution.
- Edge: history entries from a different output directory are rejected.
- Normal: inline audio and images resolve to distinct job-local files and are cleaned up.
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

    def test_speech_output(self):
        """Scenario: speech output. Input: an inline save and MP3 history. Output: file metadata. Expect a job-specific prefix, path and byte count."""
        graph = {"5": {"class_type": "SaveAudioAdvanced", "inputs": {"filename_prefix": "speech"}}}
        prepared, _ = worker.prepare({"workflow": graph}, {}, "job", "request")
        self.assertEqual(prepared["5"]["inputs"]["filename_prefix"], "request/speech_job")
        path = self.root / "outputs/request/speech_job_00001.mp3"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"audio")
        entry = {"type": "output", "subfolder": "request", "filename": path.name}
        record = {"status": {"completed": True, "status_str": "success"}, "outputs": {"5": {"audio": [entry]}}}
        self.assertEqual(worker.results(record, "request"), [{"node": "5", "path": str(path), "bytes": 5}])

    def test_custom_nodes(self):
        """Scenario: startup. Input: mounted models. Output: process arguments. Expect custom nodes disabled except Drama 3."""
        (self.root / "models").mkdir()
        with patch.object(worker.subprocess, "Popen") as start, patch.object(worker.requests, "get"):
            start.return_value.poll.return_value = None
            worker.start_comfy()
        args = start.call_args.args[0]
        self.assertIn("--disable-all-custom-nodes", args)
        index = args.index("--whitelist-custom-nodes")
        self.assertEqual(args[index + 1], "ComfyUI-Drama3")
        self.assertTrue(args[index + 2].startswith("--"))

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
        paths = worker.stage_inputs([{"name": "a.png", "image": "data:image/png;base64,YQ=="}], worker.INPUTS, [])
        prepared, seed = worker.prepare({"workflow": "example.json"}, paths, "job", "job")
        self.assertIsNone(seed)
        self.assertEqual((self.root / prepared["1"]["inputs"]["image"]).read_bytes(), b"a")
        self.assertEqual(prepared["2"]["inputs"]["filename_prefix"], "job/a")

    def test_audio(self):
        """Scenario: mixed references. Input: image and audio paths. Output: prepared graph. Expect both files staged during execution and removed afterward."""
        for name in ("a.png", "b.wav"):
            (self.root / "inputs" / name).write_bytes(name.encode())
        graph = {"1": {"class_type": "LoadImage", "inputs": {"image": "a.png"}},
                 "2": {"class_type": "LoadAudio", "inputs": {"audio": "b.wav"}}}

        def execute(prepared, job_id, output_id):
            for key, field, name in (("1", "image", "a.png"), ("2", "audio", "b.wav")):
                path = worker.INPUTS / prepared[key]["inputs"][field]
                self.assertEqual(path.read_bytes(), name.encode())
            return []

        with patch.object(worker, "execute", side_effect=execute) as run:
            result = worker.handler({"input": {"workflow": graph, "images": ["a.png"], "audio": ["b.wav"]}})
            self.assertIn("prompt_id", result)
            run.assert_called_once()
        self.assertEqual(list(worker.INPUTS.iterdir()), [])

    @patch("worker.execute", return_value=[])
    def test_preset_output_id(self, execute):
        """Normal: a preset with output_id should use that directory and an independent prompt ID."""
        data = {"workflow": "krea2-t2i", "prompt": "draw", "output_id": "request-42"}
        result = worker.handler({"input": data})
        graph, prompt_id, output_id = execute.call_args.args
        self.assertEqual(output_id, "request-42")
        self.assertEqual(prompt_id, result["prompt_id"])
        self.assertNotEqual(prompt_id, output_id)
        [save] = [node for node in graph.values() if node["class_type"] == "SaveImage"]
        self.assertEqual(save["inputs"]["filename_prefix"], f"request-42/image_{prompt_id}")

    @patch("worker.execute")
    def test_invalid_output_id(self, execute):
        """Edge: unsafe IDs and symlinks should return an error without submitting the prompt."""
        (self.root / "outputs").mkdir()
        (self.root / "outputs/link").symlink_to(self.root / "inputs")
        for value in [None, 1, "", ".", "..", "/tmp", "a/b", "a\b", "x" * 129, "link"]:
            with self.subTest(value=value):
                data = {"workflow": "krea2-t2i", "prompt": "draw", "output_id": value}
                self.assertIn("error", worker.handler({"input": data}))
        execute.assert_not_called()

    def test_wrong_directory(self):
        """Edge: history reporting a sibling directory should raise instead of returning its file."""
        other = self.root / "outputs/other"
        other.mkdir(parents=True)
        (other / "file.png").touch()
        entry = {"type": "output", "subfolder": "other", "filename": "file.png"}
        record = {"status": {"completed": True, "status_str": "success"},
                  "outputs": {"1": {"images": [entry]}}}
        with self.assertRaisesRegex(RuntimeError, "outside job directory"):
            worker.results(record, "request")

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
            {"workflow": {"1": {"class_type": "LoadAudio", "inputs": {"audio": "missing.wav"}}}},
            {"workflow": {}, "audio": ["../clip.wav"]},
            {"workflow": "ltx2.5-t2v", "prompt": "test", "audio": ["clip.wav"]},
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
