# RunPod network storage for comfyui-vid

The queue-based Serverless image automatically discovers models and LoRAs on the attached network volume. **Put `models/` directly at the volume root.** The [worker](worker.py#L175) starts ComfyUI with `--models-directory /runpod-volume/models` by default. It fails at startup if that directory is missing.

Adding weights requires no image rebuild, symlinks, or `extra_model_paths.yaml`. The worker loads weights on demand and does not download missing files or load custom nodes from the volume.

## Volume layout

This example includes the default weights for Flux 2 Klein 9B and LTX 2.5, plus two example LoRAs. Upload only the weights your workflows use. See [the preset manifest](workflows.py#L7) for all five model families.

```text
/runpod-volume/
├── models/
│   ├── diffusion_models/
│   │   ├── flux-2-klein-9b-fp8.safetensors
│   │   └── ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors
│   ├── text_encoders/
│   │   ├── qwen_3_8b_fp8mixed.safetensors
│   │   └── gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors
│   ├── vae/
│   │   ├── full_encoder_small_decoder.safetensors
│   │   ├── ltx-2.5-video-vae-bf16.safetensors
│   │   └── ltx-2.5-audio-vae-bf16.safetensors
│   ├── loras/
│   │   ├── flux/
│   │   │   └── my-style.safetensors
│   │   └── ltx/
│   │       └── my-motion.safetensors
│   ├── checkpoints/
│   ├── controlnet/
│   ├── clip_vision/
│   ├── upscale_models/
│   └── embeddings/
├── inputs/
│   └── reference.png
├── workflows/
│   └── custom.json
└── outputs/
    └── <output_id>/
```

Use `inputs/` for source images and `workflows/` for optional ComfyUI API-format JSON files. The worker creates `outputs/` automatically and saves generated files under `outputs/<output_id>/`. Set `input.output_id` to choose that directory or omit it to use the returned `prompt_id`.

## Prepare the volume on a Pod

[RunPod mounts the same volume at different default paths](https://docs.runpod.io/storage/overview) on a Pod and a Serverless worker.

| Pod | Serverless worker |
| --- | --- |
| `/workspace/models/` | `/runpod-volume/models/` |
| `/workspace/models/loras/` | `/runpod-volume/models/loras/` |
| `/workspace/inputs/` | `/runpod-volume/inputs/` |
| `/workspace/workflows/` | `/runpod-volume/workflows/` |
| `/workspace/outputs/` | `/runpod-volume/outputs/` |

With the volume mounted at `/workspace`, run these commands in Bash on the Pod.

```bash
cd /workspace || exit 1
mkdir -p models/{diffusion_models,text_encoders,vae,loras,checkpoints,controlnet,clip_vision,upscale_models,embeddings}
mkdir -p inputs workflows outputs
```

Upload the files under `/workspace/models/`. An extra `ComfyUI/` directory would put the weights outside the worker's default search path. Attach the same volume to the Serverless endpoint.

## Apply a LoRA

ComfyUI discovers LoRAs automatically. To apply one, specify its path relative to `models/loras/` in `input.loras`. The Krea 2 and Moss image-editing presets also apply their configured edit LoRA automatically.

```json
{
  "input": {
    "workflow": "flux2-klein-9b-t2i",
    "prompt": "A cinematic mountain landscape",
    "loras": [
      {
        "name": "flux/my-style.safetensors",
        "strength": 0.8
      }
    ]
  }
}
```

## Override preset weights

Use `input.models` to override individual filenames. Omitted keys keep their preset defaults. Replacement weights must be compatible with the preset architecture.

| Key | Directory relative to the volume root |
| --- | --- |
| `unet` | `models/diffusion_models/` |
| `clip` | `models/text_encoders/` |
| `vae`, `audio_vae` | `models/vae/` |
| `edit_lora` | `models/loras/` |

This example assumes you uploaded `my-custom-flux.safetensors` to `models/diffusion_models/`.

```json
{
  "input": {
    "workflow": "flux2-klein-9b-t2i",
    "prompt": "A cinematic mountain landscape",
    "models": {
      "unet": "my-custom-flux.safetensors",
      "clip": "qwen_3_8b_fp8mixed.safetensors",
      "vae": "full_encoder_small_decoder.safetensors"
    }
  }
}
```

For custom API graphs, set model and LoRA filenames directly in the loader nodes.
