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

FFmpeg is installed in the runtime. CI executes it, checks imports for the bundled
Python scripts, and validates the MiniMax first/last-frame inputs and image nodes.

The Python scripts, node lock and dependency files are available under
`/opt/comfyui-tools`. The model availability server uses the Python standard
library. The build helper `install_nodes.py` resolves its configuration relative
to its own location and needs `packaging`.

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

## Image behavior

- ComfyUI listens on port 8188 and writes outputs to `/ComfyUI/output`.
- The entrypoint links files from the mounted model volume into `/ComfyUI/models`.
- The model availability server listens on port 8189 by default.

## Build

```bash
docker buildx build --platform linux/amd64 -t comfyui-vid:test .
```

## Run

Attach a Runpod Network Volume to the pod at `/workspace`. Put your weights in
`/workspace/models`, with model categories such as `diffusion_models`,
`text_encoders`, `vae`, and `loras` immediately below it. If the volume uses a
different layout, set `WORKSPACE_S3_DIR` to the directory containing those categories.

```bash
docker run --rm \
  --gpus all \
  -p 8188:8188 \
  -p 8189:8189 \
  -v /path/to/workspace:/workspace:ro \
  comfyui-vid:test
```

Open ComfyUI at `http://localhost:8188`. The model availability server checks and
links files already on the volume, including files added after startup:

```bash
curl -G 'http://localhost:8189/' \
  --data-urlencode 'files=diffusion_models/model.safetensors' \
  --data-urlencode 'files=vae/model-vae.safetensors'
```

The response reports each requested file as linked, already available
(`skipped`), or missing (`error`). `GET /status` reports whether the configured
volume directory exists. Set `COMFYUI_SYNC_SERVER_ENABLED=0` to disable the
availability server. Models on the mounted volume are still linked at startup.

## Validation

```bash
docker run --rm -i --entrypoint python3 comfyui-vid:test - < smoke_image.py
```

## Notes

- This image requires an NVIDIA GPU at runtime.
- If `sageattention` is installed, the entrypoint can enable `--use-sage-attention`.
- The local build I verified for this repo targets `linux/amd64`.
