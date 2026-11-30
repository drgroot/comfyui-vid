# ComfyUI Image Generation and MiniMax H3

An image-focused RunPod container for FLUX.2 (including Klein), Krea 2, MOSS-Image,
SDXL, image-to-image, reference-image editing, ControlNet/OpenPose, and native
MiniMax H3 image-to-video and first/last-frame generation.
The directory and Docker Hub tag remain `comfyui-vid` for existing deployments.

## Included nodes

- Current ComfyUI core: native FLUX.2, Krea 2, MOSS-Image and SDXL loaders,
  LoRAs, VAE encoding, sampling, ControlNet application, and reference latents.
- `ComfyUI-Krea2-Regional` for regional prompts and per-region LoRAs, including
  the Ideogram JSON and Apply Regional nodes used by `promptbox` workflows.
- `ComfyUI-GGUF` for quantized diffusion models and encoders.
- `comfyui_controlnet_aux` for OpenPose, DWPose, depth, canny and other preprocessors.
- `ComfyUI-KJNodes` and `ComfyUI_essentials` for image utilities.
- `ComfyUI-Impact-Pack`, `ComfyUI-Impact-Subpack`, and `comfyui_segment_anything`
  for masks, segmentation and FaceDetailer.
- `ComfyUI_smZNodes` for `CLIP Text Encode++`.

WanVideoWrapper, Wan-SVI2Pro-FLF, LTXVideo and VideoHelperSuite are no longer
installed. `basic.json` is a legacy video workflow and is not copied into the
image. MiniMax H3 uses ComfyUI's native video nodes; no additional video-node
repository is needed.

## Image and reference workflows

Use the native NVIDIA/PyTorch nodes on RunPod; the local Python client's
`flux2klein_mlx` model is specific to Apple Silicon and is not provided here.

For image-to-image, use `LoadImage` → `VAEEncode` as the sampler latent and choose
an appropriate denoise strength. Use the model's matching text encoder and VAE.
For reference-conditioned generation, encode the reference image and connect it
through `ReferenceLatent` or `ReferenceMultiLatent` to the conditioning.
For Krea 2, use a reference/edit-capable checkpoint and the reference method
specified by that checkpoint's workflow (`FluxKontextMultiReferenceLatentMethod`
is the core reference-method selector). Installing nodes alone does not give a
text-to-image checkpoint reference-editing capabilities. ControlNet weights must
also match the target model family; SDXL ControlNets are not interchangeable with
FLUX or Krea weights. Model files are downloaded separately, not baked in.

## MiniMax H3 nodes

The pinned ComfyUI core includes `MiniMaxH3ImageToVideo`, with optional
`first_frame` and `last_frame` IMAGE inputs. Connect only `first_frame` for I2V,
or both inputs for first/last-frame generation. Supporting nodes include
`EmptyMiniMaxH3LatentAV`, `MiniMaxH3SigmaShift`, `MiniMaxH3AddGuide`,
`VAEDecodeAudio`, `CreateVideo` and `SaveVideo`. The `CLIPLoader` text encoder
family is `minimax`. These nodes run the local model on the pod.

Model weights are separate downloads: use the H3 **fl2va** diffusion model for
I2V/first-last-frame, the MiniMax H3 Qwen3-VL text encoder, the H3 video VAE and,
when generating audio, its audio VAE. Place them in `models/diffusion_models`,
`models/text_encoders` and `models/vae`, respectively. Select weight formats
compatible with the GPU and CUDA version. See the
[official native H3 documentation](https://docs.comfy.org/tutorials/video/minimax/minimax-h3-native)
for model variants and sampling settings. No workflow files are added here.

## Runtime tools and Python scripts

Rclone is installed in the builder and its executable is copied to `/usr/bin/rclone`
in the final image. FFmpeg is installed in the runtime too. CI executes both
binaries, checks imports for every bundled Python script, and validates the
MiniMax first/last-frame inputs along with the image nodes.

Every top-level Python script in this directory, plus the node lock and dependency
files, is available under `/opt/comfyui-tools`. The sync server and tests use the
Python standard library; `smoke_image.py` also needs PyTorch, and the build helper
`install_nodes.py` needs `packaging`. Both are installed. The build helper resolves
its configuration relative to its own location; it is for rebuilding node sources,
not a step needed to start ComfyUI. For example, run the sync-server tests with:

```bash
python3 -m unittest discover -s /opt/comfyui-tools -p 'test_*.py'
```

## Smaller pulls

The image-only baseline measured **5.62 GiB of compressed layers**, compared with
**8.38 GiB** for the previously published image (about **33% less to download**).
Actual pull time also depends on RunPod host caching, bandwidth and extraction.

The runtime uses Ubuntu and PyTorch CUDA 12.8 wheels instead of layering those
wheels over a second NVIDIA CUDA/cuDNN runtime. Build tools live only in a builder
stage. All image-node dependencies are resolved together under `constraints.txt`
to prevent replacement copies of PyTorch and Transformers across layers. The
large PyTorch layer is kept separate from the node sources for cache reuse.
Only runtime scripts and configuration are copied from the build context.

`nodes.lock` pins ComfyUI and every custom-node repository. To update a package,
replace its commit and rebuild; changing application scripts does not invalidate
the dependency stages. Build with `--pull` when refreshing the Ubuntu base.
CI starts ComfyUI on CPU and checks image, reference, segmentation, pose and H3 nodes
before publishing. This checks node registration, not GPU generation quality.

CUDA 12.8 / PyTorch 2.8 is retained for compatibility with the previous image.
The pinned ComfyUI version disables its optimized comfy-kitchen CUDA backend on
CUDA versions below 13 and uses available fallback implementations. GPU generation
and quantized-model performance still need validation on the target RunPod GPU.

## Image Behavior

- The default command launches ComfyUI on `0.0.0.0:8188`
- A sidecar sync server listens on `0.0.0.0:8189` by default
- Models live under `/ComfyUI/models`
- Outputs are written under `/ComfyUI/output`
- `entrypoint.sh` starts the sync server in the background and then `exec`s ComfyUI

## Build

```bash
docker buildx build --platform linux/amd64 -t comfyui-vid:test .
```

## Run

```bash
docker run --rm \
  --gpus all \
  -p 8188:8188 \
  -p 8189:8189 \
  -v /path/to/workspace:/workspace \
  comfyui-vid:test
```

Then open `http://localhost:8188`.

To fetch files from the `b2` rclone remote into ComfyUI's model directory, call:

```bash
curl -G 'http://localhost:8189/' \
  --data-urlencode 'files=checkpoints/foo.safetensors' \
  --data-urlencode 'files=vae/bar.safetensors'
```

The sync server:

- Copies from `b2:<path>` into `/ComfyUI/models/<path>`
- Skips files that already exist locally
- Runs up to 2 copies in parallel by default, with 8 ranged download streams per copy
- Accepts repeated `files` query parameters, form payloads, or JSON with `{"files": ["..."]}`

### Download status (no SSH required)

Open `http://<server>:8189/status` in a browser, or run `curl http://localhost:8189/status`.
This unauthenticated, read-only endpoint returns formatted JSON listing rclone PIDs,
the currently open model files (including temporary `.partial` files), their logical
size (`size`, `size_bytes`), and allocated disk space (`allocated`, `allocated_bytes`).
Sizes use human-readable units such as `1.5 GiB`. `requested_file` identifies the
target of copies launched by this image when it can be inferred, including before
the output file is opened. An empty `processes` list means no visible rclone processes.

Inspection uses Python's standard library and Linux `/proc`; no SSH, `ps`, `lsof`,
extra Python packages, or rclone remote-control server is required. It includes both
startup downloads and copies requested through the sync server in the same PID
namespace. Only writable files under the models directory are listed; command lines
and credentials are not returned. Inaccessible processes/files are reported where
detectable, and a missing `/proc` returns HTTP 503.

These are disk-size snapshots, not completion percentages: rclone may preallocate
files. Refresh to take another snapshot. The sync server starts before the startup
download queue so `/status` remains available while models are downloading.

Useful environment variables:

- `COMFYUI_SYNC_SERVER_ENABLED=0` disables the sidecar server
- `COMFYUI_SYNC_SERVER_HOST` and `COMFYUI_SYNC_SERVER_PORT` change the bind address
- `COMFYUI_SYNC_MAX_JOBS` changes the parallel copy limit (default: 2)
- `COMFYUI_SYNC_RCLONE_REMOTE` changes the rclone remote name from the default `b2`

### Startup model downloads

Set `SECRET_RCLONE_CONFIG` to the contents of an rclone configuration and set `DOWNLOAD_MODELS` to a comma- or newline-separated list of model paths relative to `/ComfyUI/models`. `COMFYUI_SYNC_RCLONE_REMOTE` selects the rclone remote and defaults to `b2`.

For example:

```bash
docker run --rm --gpus all \
  -e SECRET_RCLONE_CONFIG="$(<rclone.conf)" \
  -e COMFYUI_SYNC_RCLONE_REMOTE=b2 \
  -e DOWNLOAD_MODELS=$'checkpoints/model.safetensors\nvae/model-vae.safetensors\nloras/style.safetensors' \
  comfyui-vid:test
```

At startup, each entry is copied from `${COMFYUI_SYNC_RCLONE_REMOTE:-b2}:<path>` to `/ComfyUI/models/<path>`—`b2:<path>` when the default remote is used. Downloads begin in the background, so ComfyUI starts immediately; wait for a model's transfer to finish before running a workflow that needs it.

`COMFYUI_MODEL_DOWNLOAD_JOBS` limits simultaneous startup downloads (default: 2). Each large file uses 8 ranged download streams after 64 MiB, which is a good starting point for model checkpoints without starting every listed model at once. Increase either setting only after measuring the available bandwidth and object-store rate limits.

## Validation

```bash
docker run --rm -i --entrypoint python3 comfyui-vid:test - < smoke_image.py
```

## Notes

- This image requires an NVIDIA GPU at runtime.
- If `sageattention` is installed, the entrypoint can enable `--use-sage-attention`.
- The local build I verified for this repo targets `linux/amd64`.
