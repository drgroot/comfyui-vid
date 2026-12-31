"""Native ComfyUI API graphs. Each node returns a link to its first output."""

import math
import secrets
from pathlib import PurePosixPath

MODELS = {
    "krea2": {
        "unet": "krea2_turbo_fp8_scaled.safetensors",
        "clip": "qwen3vl_4b_fp8_scaled.safetensors",
        "vae": "qwen_image_vae.safetensors",
        "edit_lora": "krea2_style_reference.safetensors",
    },
    "flux2-klein-9b": {
        "unet": "flux-2-klein-9b-fp8.safetensors",
        "clip": "qwen_3_8b_fp8mixed.safetensors",
        "vae": "full_encoder_small_decoder.safetensors",
    },
    "moss": {
        "unet": "moss_image_sft_int8_convrot.safetensors",
        "clip": "qwen3.5_9b_w4a8_gptq.safetensors",
        "vae": "flux2-vae_small.safetensors",
        "edit_lora": "moss_image_edit_lora_rank_64_bf16.safetensors",
    },
    "ltx2.5": {
        "unet": "ltx-2.5-22b-distilled-transformer-comfy-int8-convrot.safetensors",
        "clip": "gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors",
        "vae": "ltx-2.5-video-vae-bf16.safetensors",
        "audio_vae": "ltx-2.5-audio-vae-bf16.safetensors",
    },
    "minimaxh3": {
        "unet": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "vae": "minimax_h3_video_vae_int8_convrot.safetensors",
        "audio_vae": "minimax_h3_audio_vae_fp32.safetensors",
    },
}
ENCODERS = {"krea2": "krea2", "flux2-klein-9b": "flux2", "moss": "moss_image",
            "ltx2.5": "ltxv", "minimaxh3": "minimax"}
PRESETS = {
    f"{family}-{mode}": (family, mode)
    for family, files in MODELS.items()
    for mode in (("t2v", "i2v") if "audio_vae" in files else ("t2i", "i2i"))
}


def relative_name(value):
    if (not isinstance(value, str) or not value or "\\" in value or "\x00" in value
            or PurePosixPath(value).is_absolute() or ".." in value.split("/") or value == "."):
        raise ValueError("Expected a relative filename")
    return value


def integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer between {low} and {high}")
    return value


class Graph(dict):
    def add(self, kind, **inputs):
        key = str(len(self) + 1)
        self[key] = {"class_type": kind, "inputs": inputs}
        return [key, 0]

    def sample(self, seed, sampler, guider, sigmas, latent):
        noise = self.add("RandomNoise", noise_seed=seed)
        sampler = self.add("KSamplerSelect", sampler_name=sampler)
        return self.add("SamplerCustomAdvanced", noise=noise, guider=guider,
                        sampler=sampler, sigmas=sigmas, latent_image=latent)


def second(link):
    return [link[0], 1]


def image_graph(g, family, model, clip, vae, prompt, refs, size, seed):
    add = g.add
    latent = add("EmptyLatentImage" if family == "krea2" else "EmptyFlux2LatentImage",
                 **size, batch_size=1)
    if family == "krea2" and refs:
        pos = add("TextEncodeQwenImageEditPlus", clip=clip, vae=vae, prompt=prompt,
                  **{f"image{i}": ref for i, ref in enumerate(refs, 1)})
        pos = add("FluxKontextMultiReferenceLatentMethod", conditioning=pos,
                  reference_latents_method="index_timestep_zero")
        model = add("ModelSamplingFlux", model=model, max_shift=1.15, base_shift=0.5, **size)
    elif family == "moss" and refs:
        inputs = {f"images.image_{i}": ref for i, ref in enumerate(refs)}
        inputs.update(clip=clip, vae=vae, edit_format="Moss-Image-Edit", image_strength=1.0)
        pos = add("TextEncodeMOSSImageEdit", prompt=prompt, **inputs)
        neg = add("TextEncodeMOSSImageEdit", prompt="", **inputs)
    else:
        pos = add("CLIPTextEncode", clip=clip, text=prompt)
    if family != "moss":
        neg = add("ConditioningZeroOut", conditioning=pos)
    elif not refs:
        neg = add("CLIPTextEncode", clip=clip, text="")

    if family == "flux2-klein-9b":
        for ref in refs:
            encoded = add("VAEEncode", pixels=ref, vae=vae)
            pos = add("ReferenceLatent", conditioning=pos, latent=encoded)
            neg = add("ReferenceLatent", conditioning=neg, latent=encoded)
        guider = add("CFGGuider", model=model, positive=pos, negative=neg, cfg=1.0)
        sigmas = add("Flux2Scheduler", steps=4, **size)
        samples = g.sample(seed, "euler", guider, sigmas, latent)
    else:
        settings = (8, 1.0, "euler", "simple")
        if family == "moss":
            model = add("SkipLayerGuidanceDiTSimple", model=model, double_layers="",
                        single_layers="22", start_percent=0.0, end_percent=1.0 if refs else 0.5)
            settings = (30, 4.0, "euler", "normal") if refs else (25, 2.5, "er_sde", "simple")
        steps, cfg, sampler, schedule = settings
        samples = add("KSampler", model=model, positive=pos, negative=neg, latent_image=latent,
                      seed=seed, steps=steps, cfg=cfg, sampler_name=sampler, scheduler=schedule, denoise=1.0)
    pixels = add("VAEDecode", samples=samples, vae=vae)
    add("SaveImage", images=pixels, filename_prefix="image")


def video_graph(g, family, model, clip, vae, audio_vae, prompt, refs, size, seed, frames):
    add = g.add
    if family == "ltx2.5":
        pos = add("CLIPTextEncode", clip=clip, text=prompt)
        neg = add("CLIPTextEncode", clip=clip, text="")
        cond = add("LTXVConditioning", positive=pos, negative=neg, frame_rate=24)
        video = add("EmptyLTXVLatentVideo", **size, length=frames, batch_size=1)
        if refs:
            video = add("LTXVImgToVideoInplace", vae=vae, image=refs[0], latent=video,
                        strength=1.0, bypass=False)
        audio = add("LTXVEmptyLatentAudio", audio_vae=audio_vae, frames_number=frames,
                    frame_rate=24, batch_size=1)
        latent = add("LTXVConcatAVLatent", video_latent=video, audio_latent=audio)
        guider = add("LTXVDualCFGGuider", model=model, positive=cond, negative=second(cond),
                     video_cfg=1.0, audio_cfg=1.0)
        sigmas = add("ManualSigmas", sigmas="1, 0.99375, 0.9875, 0.98125, 0.975, 0.909375, 0.725, 0.421875, 0")
        av = g.sample(seed, "euler_ancestral", guider, sigmas, latent)
        video = add("LTXVSeparateAVLatent", av_latent=av)
        pixels = add("VAEDecodeTiled", samples=video, vae=vae, tile_size=512, overlap=64,
                     temporal_size=64, temporal_overlap=16)
        audio = add("LTXVAudioVAEDecode", samples=second(video), audio_vae=audio_vae)
    else:
        keys = dict(zip(("first_frame", "last_frame"), refs))
        cond = add("MiniMaxH3ImageToVideo", clip=clip, vae=vae, prompt=prompt,
                   **size, length=frames, **keys)
        guider = add("BasicGuider", model=model, conditioning=cond)
        sigmas = add("BasicScheduler", model=model, scheduler="simple", steps=20, denoise=1.0)
        av = g.sample(seed, "res_multistep", guider, sigmas, second(cond))
        pixels = add("VAEDecode", samples=av, vae=vae)
        audio = add("VAEDecodeAudio", samples=av, vae=audio_vae)
    result = add("CreateVideo", images=pixels, audio=audio, fps=24)
    add("SaveVideo", video=result, filename_prefix="video", format="mp4", **{"format.codec": "auto"})


def preset(data, images):
    name = data["workflow"]
    if name not in PRESETS:
        raise ValueError(f"Unknown workflow. Choose from {', '.join(PRESETS)} or supply API JSON")
    family, mode = PRESETS[name]
    video = mode.endswith("v")
    fields = {"workflow", "images", "prompt", "seed", "width", "height", "models", "loras"}
    if video:
        fields.add("frames")
    if data.keys() - fields:
        raise ValueError(f"Unsupported fields for {name}: {sorted(data.keys() - fields)}")
    prompt = data.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("A nonempty prompt is required")
    limit = {"krea2": 3, "ltx2.5": 1, "minimaxh3": 2}.get(family, 8)
    if mode.startswith("i") and not 1 <= len(images) <= limit:
        raise ValueError(f"{name} requires 1 to {limit} images")
    if mode.startswith("t") and images:
        raise ValueError(f"{name} takes no images")
    seed = integer(data.get("seed", secrets.randbits(63)), "seed", 0, 2**64 - 1)
    size = {}
    for field, default in zip(("width", "height"), (960, 544) if video else (1024, 1024)):
        size[field] = integer(data.get(field, default), field, 64, 4096)
        if size[field] % (32 if video else 16):
            raise ValueError(f"{field} must be divisible by {32 if video else 16}")
    overrides = data.get("models", {})
    if not isinstance(overrides, dict) or overrides.keys() - MODELS[family].keys():
        raise ValueError(f"Expected models with keys from {list(MODELS[family])}")
    files = {key: relative_name(v) for key, v in (MODELS[family] | overrides).items()}
    g = Graph()
    model = g.add("UNETLoader", unet_name=files["unet"], weight_dtype="default")
    clip = g.add("CLIPLoader", clip_name=files["clip"], type=ENCODERS[family])
    vae = g.add("VAELoader", vae_name=files["vae"])
    loras = data.get("loras", [])
    if not isinstance(loras, list):
        raise ValueError("loras must be an array")
    if images and "edit_lora" in files:
        loras = [{"name": files["edit_lora"]}, *loras]
    for lora in loras:
        if not isinstance(lora, dict) or lora.keys() - {"name", "strength"}:
            raise ValueError("Each LoRA needs a name and optional strength")
        strength = lora.get("strength", 1.0)
        if type(strength) not in (int, float) or not math.isfinite(strength):
            raise ValueError("Invalid LoRA strength")
        model = g.add("LoraLoaderModelOnly", model=model, lora_name=relative_name(lora.get("name")),
                      strength_model=strength)
    refs = [g.add("LoadImage", image=path) for path in images]
    if video:
        base, step, default = (1, 8, 121) if family == "ltx2.5" else (5, 17, 124)
        frames = integer(data.get("frames", default), "frames", base, 1000)
        if (frames - base) % step:
            raise ValueError(f"{name} requires {step}n+{base} frames")
        audio_vae = g.add("VAELoader", vae_name=files["audio_vae"])
        video_graph(g, family, model, clip, vae, audio_vae, prompt, refs, size, seed, frames)
    else:
        if family != "krea2":
            refs = [g.add("ImageScaleToTotalPixels", image=ref, upscale_method="lanczos",
                          megapixels=1.0, resolution_steps=16) for ref in refs]
        image_graph(g, family, model, clip, vae, prompt, refs, size, seed)
    return g, seed
