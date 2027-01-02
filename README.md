# ComfyUI on Runpod Serverless

One queue worker keeps a private ComfyUI process warm on localhost. Requests select a native preset, send a ComfyUI API graph, or load one from the network volume. Weights and LoRAs stay on the volume. The image allows only the pinned [Drama 3](https://github.com/PedroMarinhoDev/ComfyUI-Drama3) custom node pack, starts no download service and disables partner nodes.

The build omits the browser template gallery and embedded help to reduce cold-start downloads. ComfyUI logs a missing `comfyui-workflow-templates` error at startup. This affects the gallery only. The worker builds the presets locally.

## Deploy

1. Build and push the image to a registry accessible to Runpod. The default release is [ComfyUI v0.50.0](https://github.com/Comfy-Org/ComfyUI/releases/tag/v0.50.0). Override it with `--build-arg COMFYUI_VERSION=0.50.0` using a bare semantic version. The build fetches the release tag without a checksum.
2. Create a [queue-based Serverless endpoint](https://docs.runpod.io/serverless/endpoints/overview) with the image, the default container command and a GPU compatible with the chosen weight formats. Attach the network volume at `/runpod-volume`. Keep one concurrent request per worker and scale by adding workers. No public ComfyUI port is required.
3. Allow enough execution time for model loading and video generation. Set the endpoint execution timeout above `COMFY_TIMEOUT` (default 1800 seconds) with room for startup. A timed-out prompt is canceled and the worker requests replacement.
4. Restrict endpoint access to trusted users. Custom graphs can invoke installed ComfyUI nodes with access to the mounted files. Use a dedicated volume and manage output retention yourself.

```sh
docker build -t YOUR_REGISTRY/comfyui-vid:0.50.0 .
docker push YOUR_REGISTRY/comfyui-vid:0.50.0
```

## Volume layout

```text
/runpod-volume/
  models/
    diffusion_models/    # unet
    text_encoders/       # clip
    vae/                 # vae and audio_vae
    loras/               # edit_lora and optional additional LoRAs
    checkpoints/         # optional for custom graphs
  inputs/                # source images
  workflows/             # optional API-format JSON files
  outputs/<output_id>/   # defaults to the prompt ID
```

The [model manifest in workflows.py](workflows.py) lists the exact default filenames for each family. Provide only the files needed for the presets you use. The defaults follow the [ComfyUI workflow templates](https://github.com/Comfy-Org/workflow_templates/tree/main/templates), including quantized encoders. Check the target GPU's compatibility before deploying. Use `input.models` to override individual filenames relative to their model folders. Changing a filename does not change the architecture or sampling schedule.

## Submit a job

Set `RUNPOD_API_KEY` and `ENDPOINT_ID` in your client environment. Put both reference images in `/runpod-volume/inputs/`. Submit to [Runpod /run](https://docs.runpod.io/serverless/endpoints/send-requests) and use the returned Runpod job ID for status requests.

```sh
base="https://api.runpod.ai/v2/$ENDPOINT_ID"
curl -fsS "$base/run" \
  -H "Authorization: Bearer $RUNPOD_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "input": {
      "workflow": "flux2-klein-9b-i2i",
      "prompt": "Keep the bicycle from image one and place it on the street in image two.",
      "images": ["bike.png", "street.jpg"],
      "seed": 42
    }
  }'

curl -fsS "$base/status/$JOB_ID" -H "Authorization: Bearer $RUNPOD_API_KEY"
```

Set `input.output_id` on a preset or custom workflow to choose the directory before submission. For example, `"output_id": "request-42"` writes under `outputs/request-42/`. Use 1–128 ASCII letters, digits, hyphens or underscores. Each submission still gets a fresh ComfyUI prompt ID. With a custom output directory, filenames include that ID so retries save separate files. Use the returned `files` list to identify the files for a particular run. Omit `output_id` to keep the default directory and filenames.

A completed job returns an `output` object like this. The ComfyUI prompt ID is separate from the Runpod job ID. Read the files from the shared volume. No media bytes or public URLs are returned.

```json
{
  "prompt_id": "6caf0096-f0e2-40c0-a735-a41686fac411",
  "seed": 42,
  "files": [
    {"node": "19", "path": "/runpod-volume/outputs/6caf0096-f0e2-40c0-a735-a41686fac411/image_00001_.png", "bytes": 1823450}
  ]
}
```

## Built-in workflows

| Workflow names | Input images for I2I or I2V | Output |
| --- | --- | --- |
| `krea2-t2i`, `krea2-i2i` | 1–3 style references with the Krea 2 style LoRA | One PNG |
| `flux2-klein-9b-t2i`, `flux2-klein-9b-i2i` | 1–8 ordered references for the distilled model | One PNG |
| `moss-t2i`, `moss-i2i` | 1–8 ordered references with the MOSS edit LoRA | One PNG |
| `ltx2.5-t2v`, `ltx2.5-i2v` | One starting frame | MP4 with audio, 24 fps, 121 frames by default |
| `minimaxh3-t2v`, `minimaxh3-i2v` | First frame and optional last frame | MP4 with audio, 24 fps, 124 frames by default |

All presets require a nonempty `prompt`. Text-only presets take no images. Image dimensions default to 1024 × 1024 and must be multiples of 16. Video defaults to 960 × 544 and requires multiples of 32. LTX-2.5 uses a single distilled pass and accepts frame counts of 8n+1. MiniMax H3 uses the fl2va model with optional keyframes and accepts 17n+5 frames. Higher resolutions, more references and longer clips require more memory. Omit `seed` for a random seed.

Examples below show the contents of `input`. Additional model-only LoRAs apply in array order. Krea and MOSS I2I load their required edit LoRA automatically. Override it via `models.edit_lora`.

```json
{
  "workflow": "krea2-t2i",
  "prompt": "A blue enamel teapot on a sunlit windowsill",
  "models": {"unet": "krea/krea2_turbo_fp8_scaled.safetensors"},
  "loras": [{"name": "styles/print.safetensors", "strength": 0.7}]
}
```

```json
{"workflow": "ltx2.5-t2v", "prompt": "A sailboat crosses a misty bay at dawn", "frames": 97}
```

```json
{"workflow": "minimaxh3-i2v", "prompt": "The camera rises slowly above the harbor", "images": ["harbor.png"], "frames": 124}
```

Each `images` entry can be a filename under `inputs/`, an alias such as `{"name":"start.png","path":"scene/first.png"}`, or `{"name":"start.png","image":"<base64 or data URI>"}`. Keep names unique. Prefer volume paths for large inputs. Staged images are removed after each job.

## Drama 3 text to audio

Send an inline API graph with `Drama3Loader` feeding `Drama3Generate` and `Drama3CodecLoader` supplying the codec to `Drama3Decode`. Connect the generated codes to the decoder and save its audio with `SaveAudioAdvanced` using `"format": "mp3"` and `"format.quality": "320k"`. Mount the converted Drama 3 model under `models/diffusion_models/` and its codec under `models/vae/`. Text-only generation needs no reference clip or ASR weights. Review the [Fish Audio license](https://huggingface.co/fishaudio/drama-3/blob/main/LICENSE) before deployment.

## Custom workflows

Use ComfyUI's **Export (API)** format with node IDs, `class_type` and `inputs`. Paste the graph into `input.workflow` or save it as `/runpod-volume/workflows/edit.json` and pass `"workflow": "edit.json"`. A graph wrapped in `{"prompt": {...}}` also works. Editor canvas JSON with `nodes` and `links` requires exporting in API format first.

Set model filenames, prompts, seeds and LoRA nodes directly in custom graphs. Supply each literal `LoadImage` filename through `images`. Include a `SaveImage`, `SaveVideo` or `SaveAudioAdvanced` node with a relative literal `filename_prefix`. The worker prepends the output directory and returns all saved files reported by ComfyUI. Preview-only graphs produce a job error.

For inline graphs, list each literal `LoadAudio` filename in `input.audio`, for example `"audio": ["job/voice.wav"]`. Paths are relative to the volume’s `inputs/` directory. The worker stages audio alongside images and rewrites both loaders to job-local paths.

This minimal example round-trips an image without any model weights.

```json
{
  "input": {
    "images": ["bike.png"],
    "workflow": {
      "1": {"class_type": "LoadImage", "inputs": {"image": "bike.png"}},
      "2": {"class_type": "SaveImage", "inputs": {"images": ["1", 0], "filename_prefix": "copy"}}
    }
  }
}
```

## Local Runpod tests

The [Serverless tests workflow](.github/workflows/serverless-tests.yml) runs on pull requests, pushes to main and manual dispatch. It builds a CPU variant and needs no Runpod token, network volume, GPU or model weights. The tests create temporary files and launch the real worker using [Runpod's local testing modes](https://docs.runpod.io/serverless/development/local-testing).

```sh
docker build --build-arg TORCH_VARIANT=cpu -t comfyui-vid:cpu-test .
docker run --rm -i --entrypoint python3 comfyui-vid:cpu-test - < test_worker.py
docker run --rm -i --entrypoint python3 comfyui-vid:cpu-test - < test_endpoints.py
```

The CLI test passes a graph via `--test_input`. The HTTP tests launch `--rp_serve_api` on loopback, check the simulated `/run` acknowledgment and use `/runsync` to verify a saved image and an invalid request. Local `/run` only returns a simulated job ID. Hosted queue processing and GPU inference require separate deployment tests.

## Image verification

```sh
docker run --rm -i --entrypoint python3 YOUR_REGISTRY/comfyui-vid:0.50.0 - < test_worker.py
docker run --rm -i --entrypoint python3 YOUR_REGISTRY/comfyui-vid:0.50.0 - < smoke_image.py
```

The CPU smoke test uses placeholder model filenames to validate every preset with ComfyUI, then runs an actual custom graph through the handler and decodes the resulting video. Run a generation job with each chosen set of real weights on the target GPU to verify inference.
