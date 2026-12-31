"""Jiv 1.12.0: Automated local AI Setup Center (hardware-aware).

Reuses devices.py and hardware.py to classify the computer into a VRAM/compute tier:
  cpu_only | vram_4 | vram_6_8 | vram_12 | vram_16plus | apple_silicon

Builds a recommended install plan (Ollama + chat model, ComfyUI engine, image/video models,
optional Colibri link-only), lets the user choose an install drive/folder, checks free disk
space up front, and downloads only when the user clicks Install (resumable Range downloads
with SHA-256 checks). Jiv never bundles model weights.
"""
import asyncio, hashlib, json, os, platform, shutil, subprocess, sys, time, uuid
from pathlib import Path
import httpx

from . import hardware as HW
from . import devices as DV
from . import colibri as COLI

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
NOWIN = 0x08000000 if IS_WIN else 0

COMFY_RELEASE_API = "https://api.github.com/repos/Comfy-Org/ComfyUI/releases/latest"
COMFY_RELEASES_URL = "https://github.com/Comfy-Org/ComfyUI/releases"

class DiskSpaceError(RuntimeError): pass
class ChecksumError(RuntimeError): pass


def default_install_dir():
    if IS_WIN:
        return str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "JivAI")
    if IS_MAC:
        return str(Path.home() / "JivAI")
    return str(Path.home() / "JivAI")


def list_drives():
    """Return available drives/mountpoints with free and total GB so users with a full C: drive can pick another drive."""
    out = []
    seen = set()
    candidates = []
    if IS_WIN:
        import string
        for ch in string.ascii_uppercase:
            p = f"{ch}:\\"
            if os.path.exists(p):
                candidates.append(p)
    else:
        candidates.append(str(Path.home()))
        candidates.append("/")
        for root in ("/Volumes", "/mnt", "/media"):
            rp = Path(root)
            if rp.exists():
                try:
                    for sub in sorted(rp.iterdir()):
                        if sub.is_dir(): candidates.append(str(sub))
                except Exception:
                    pass
    for p in candidates:
        try:
            st = os.stat(p)
            dev = getattr(st, "st_dev", p)
            if dev in seen and not IS_WIN: continue
            seen.add(dev)
            u = shutil.disk_usage(p)
            out.append({
                "path": p,
                "suggested_dir": os.path.join(p, "JivAI") if IS_WIN else (os.path.join(p, "JivAI") if p != "/" else str(Path.home() / "JivAI")),
                "free_gb": round(u.free / 1024 ** 3, 1),
                "total_gb": round(u.total / 1024 ** 3, 1),
            })
        except Exception:
            continue
    return out


def classify_tier(hw=None, gpus=None):
    """Classify machine into one of the 6 hardware tiers."""
    hw = hw if hw is not None else HW.detect()
    gpus = gpus if gpus is not None else DV.list_gpus()
    ram_gb = float(hw.get("ram_total_gb") or 0)
    apple = [g for g in gpus if g.get("vendor") == "Apple" or "Metal" in (g.get("backends") or [])]
    if apple:
        return {
            "id": "apple_silicon",
            "label": f"Mac Apple Silicon ({ram_gb:g} GB unified memory)" if ram_gb else "Mac Apple Silicon (Metal)",
            "vram_gb": round(ram_gb * 0.67, 1) if ram_gb else 10.0,
            "gpu_vendor": "Apple",
            "backend": "Metal",
            "cuda": False,
        }
    dedicated = [g for g in gpus if not g.get("integrated") and g.get("vendor") != "Software"]
    best = max(dedicated, key=lambda g: float(g.get("mem_gb") or 0)) if dedicated else None
    vram = float((best or {}).get("mem_gb") or 0)
    vendor = (best or {}).get("vendor") or "CPU"
    cuda = bool(best and "CUDA" in (best.get("backends") or []))
    backend = "CUDA" if cuda else ("ROCm" if best and "ROCm" in (best.get("backends") or []) else ("Vulkan" if best and "Vulkan" in (best.get("backends") or []) else "CPU"))
    if vram >= 15.5:
        tid, lbl = "vram_16plus", f"16 GB+ VRAM ({best['name']}, {vram:g} GB)"
    elif vram >= 11.5:
        tid, lbl = "vram_12", f"12 GB VRAM ({best['name']}, {vram:g} GB)"
    elif vram >= 5.5:
        tid, lbl = "vram_6_8", f"6–8 GB VRAM ({best['name']}, {vram:g} GB)"
    elif vram >= 3.5:
        tid, lbl = "vram_4", f"4 GB VRAM ({best['name']}, {vram:g} GB)"
    else:
        tid, lbl = "cpu_only", f"CPU-only ({ram_gb:g} GB RAM, no dedicated >=4 GB GPU)"
    return {"id": tid, "label": lbl, "vram_gb": vram, "gpu_vendor": vendor, "backend": backend, "cuda": cuda}


# Curated open-licence components. Weights are NEVER bundled; downloaded from official repos only on user click.
COMPONENTS = [
    # ---- Chat models (Ollama) ----
    {"id": "ollama", "kind": "engine", "name": "Ollama (local chat engine)", "size_gb": 0.8, "license": "MIT",
     "tiers": ["cpu_only", "vram_4", "vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "note": "Runs local chat models. Installed via the official Ollama installer with your permission."},
    {"id": "chat_qwen15", "kind": "ollama_model", "ollama_name": "qwen2.5:1.5b", "name": "Qwen 2.5 1.5B (chat)", "size_gb": 1.0, "license": "Apache-2.0",
     "tiers": ["cpu_only"], "note": "Fast, lightweight chat model for CPU-only machines."},
    {"id": "chat_qwen3b", "kind": "ollama_model", "ollama_name": "qwen2.5:3b", "name": "Qwen 2.5 3B (chat)", "size_gb": 1.9, "license": "Apache-2.0",
     "tiers": ["vram_4"], "note": "Fits comfortably on a 4 GB GPU such as GTX 1650."},
    {"id": "chat_qwen7b", "kind": "ollama_model", "ollama_name": "qwen2.5:7b", "name": "Qwen 2.5 7B (chat)", "size_gb": 4.7, "license": "Apache-2.0",
     "tiers": ["vram_6_8", "apple_silicon"], "note": "Strong general chat and tool calling for 6–8 GB VRAM or 16 GB Mac."},
    {"id": "chat_nemo12b", "kind": "ollama_model", "ollama_name": "mistral-nemo:12b", "name": "Mistral-NeMo 12B (chat)", "size_gb": 7.1, "license": "Apache-2.0",
     "tiers": ["vram_12"], "note": "High-quality 12B model for 12 GB GPUs."},
    {"id": "chat_qwen14b", "kind": "ollama_model", "ollama_name": "qwen2.5:14b", "name": "Qwen 2.5 14B (chat)", "size_gb": 9.0, "license": "Apache-2.0",
     "tiers": ["vram_16plus"], "note": "Strong reasoning and coding for 16 GB+ GPUs."},
    {"id": "chat_ablit3b", "kind": "ollama_model", "ollama_name": "huihui_ai/qwen2.5-abliterate:3b", "name": "Qwen 2.5 3B Abliterated (adult studio)",
     "size_gb": 1.9, "license": "Apache-2.0", "tiers": ["vram_4", "vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "adult_only": True, "optional": True, "note": "Fewer built-in refusals for opt-in Adult Studio fiction. Community upload; double-check facts."},

    # ---- Image & video engine (ComfyUI) ----
    {"id": "comfyui", "kind": "comfyui", "name": "ComfyUI (image & video engine)", "size_gb": 2.0, "extract_gb": 5.5, "license": "GPL-3.0",
     "tiers": ["cpu_only", "vram_4", "vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "url": COMFY_RELEASES_URL, "note": "Portable Windows build (matching NVIDIA CUDA / AMD / Intel) or Python venv on Linux/Mac."},

    # ---- Image models (Hugging Face) ----
    {"id": "comfy_multigpu", "kind": "comfy_node", "name": "ComfyUI-MultiGPU custom node (CLIP/VAE offload)",
     "size_gb": 0.01, "license": "Apache-2.0", "tiers": [], "optional": True,
     "url": "https://github.com/pollockjj/ComfyUI-MultiGPU/archive/refs/heads/main.zip",
     "dest_rel": "custom_nodes/ComfyUI-MultiGPU",
     "note": "Offloads CLIP text encoder and VAE off the primary GPU. Only auto-selected when Offload/Split mode is chosen. (Upstream repo archived Sept 2026.)"},
    {"id": "torch_directml", "kind": "comfy_pip", "name": "torch-directml (Windows AMD/Intel secondary GPU backend)",
     "size_gb": 0.08, "license": "MIT", "tiers": [], "optional": True,
     "pip_pkg": "torch-directml",
     "note": "DirectML backend for running a second ComfyUI instance on an AMD/Intel GPU on Windows. Only auto-selected when Parallel mode uses DirectML."},
    {"id": "img_sd15", "kind": "image_model", "family": "sd15", "subdir": "checkpoints",
     "filename": "v1-5-pruned-emaonly.safetensors", "name": "Stable Diffusion 1.5 (512×512 images)",
     "size_gb": 4.27, "license": "CreativeML Open RAIL-M", "tiers": ["cpu_only", "vram_4"],
     "url": "https://huggingface.co/stable-diffusion-v1-5/stable-diffusion-v1-5/resolve/main/v1-5-pruned-emaonly.safetensors",
     "note": "Reliable baseline on 4 GB VRAM (GTX 1650: ~10–15 s) and usable on CPU (slow, 1–3 min)."},
    {"id": "img_sdxl_lightning", "kind": "image_model", "family": "sdxl_lightning", "subdir": "checkpoints",
     "filename": "sdxl_lightning_4step.safetensors", "name": "SDXL-Lightning 4-step (fast 1024px)",
     "size_gb": 6.5, "license": "CreativeML Open RAIL++-M", "tiers": ["vram_4", "vram_6_8"],
     "url": "https://huggingface.co/ByteDance/SDXL-Lightning/resolve/main/sdxl_lightning_4step_unet.safetensors",
     "warning": "On 4 GB VRAM (GTX 1650), runs with --lowvram and system RAM offload (~25–45 s).",
     "note": "4-step distilled SDXL for fast high-resolution images."},
    {"id": "img_sdxl", "kind": "image_model", "family": "sdxl", "subdir": "checkpoints",
     "filename": "sd_xl_base_1.0.safetensors", "name": "SDXL 1.0 Base (1024px images)",
     "size_gb": 6.94, "license": "CreativeML Open RAIL++-M", "tiers": ["vram_6_8", "vram_12", "apple_silicon"],
     "url": "https://huggingface.co/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors",
     "note": "High-detail 1024×1024 image generation."},
    {"id": "img_flux_q4", "kind": "image_model", "family": "flux", "subdir": "diffusion_models",
     "filename": "flux1-schnell-Q4_K_S.gguf", "name": "FLUX.1-schnell Q4 GGUF (12 GB+)",
     "size_gb": 6.8, "license": "Apache-2.0", "tiers": ["vram_12", "apple_silicon"],
     "url": "https://huggingface.co/city96/FLUX.1-schnell-gguf/resolve/main/flux1-schnell-Q4_K_S.gguf",
     "note": "4-step quantized Flux for 12 GB GPUs and Apple Silicon."},
    {"id": "img_flux_fp8", "kind": "image_model", "family": "flux", "subdir": "checkpoints",
     "filename": "flux1-schnell-fp8.safetensors", "name": "FLUX.1-schnell FP8 (16 GB+)",
     "size_gb": 11.9, "license": "Apache-2.0", "tiers": ["vram_16plus"],
     "url": "https://huggingface.co/Comfy-Org/flux1-schnell/resolve/main/flux1-schnell-fp8.safetensors",
     "note": "Fast 4-step Flux FP8 for 16 GB+ VRAM."},
    {"id": "img_upscaler", "kind": "upscale_model", "family": "upscale", "subdir": "upscale_models",
     "filename": "RealESRGAN_x4plus.pth", "name": "RealESRGAN 4× Upscaler",
     "size_gb": 0.06, "license": "BSD-3-Clause", "tiers": ["cpu_only", "vram_4", "vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "url": "https://huggingface.co/ai-forever/Real-ESRGAN/resolve/main/RealESRGAN_x4.pth",
     "note": "Tiny, fast 4× upscaler that works on every tier."},

    # ---- Adult Studio optional checkpoints (18+ opt-in ONLY) ----
    {"id": "img_adult_sd15", "kind": "image_model", "family": "sd15", "subdir": "checkpoints",
     "filename": "dreamshaper_8.safetensors", "name": "DreamShaper 8 (SD 1.5, Adult Studio)",
     "size_gb": 2.13, "license": "CreativeML Open RAIL-M", "tiers": ["vram_4", "vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "url": "https://huggingface.co/Lykon/DreamShaper/resolve/main/DreamShaper_8_pruned.safetensors",
     "adult_only": True, "optional": True,
     "note": "NSFW-capable SD 1.5 community checkpoint for fictional adult art (fits 4 GB VRAM). Only in 18+ Adult Studio."},
    {"id": "img_adult_sdxl", "kind": "image_model", "family": "sdxl", "subdir": "checkpoints",
     "filename": "ponyDiffusionV6XL.safetensors", "name": "Pony Diffusion V6 XL (SDXL, Adult Studio)",
     "size_gb": 6.46, "license": "CreativeML Open RAIL++-M", "tiers": ["vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "url": "https://huggingface.co/AstraliteHeart/pony-diffusion-v6/resolve/main/v6_startWithThisOne.safetensors",
     "adult_only": True, "optional": True,
     "note": "NSFW-capable SDXL community checkpoint for fictional adult art (6–8 GB+ VRAM). Only in 18+ Adult Studio."},

    # ---- Local output safety classifier (required for Adult Studio and normal image input) ----
    {"id": "safety_classifier", "kind": "safety_classifier", "name": "Local safety check (NSFW + age estimation)",
     "size_gb": 0.9, "extract_gb": 1.2, "license": "Apache-2.0; MIT (YuNet face detector)", "tiers": [], "optional": True,
     "note": "Runs offline in ComfyUI's Python environment using Falconsai NSFW detection, FairFace ViT age estimation and OpenCV YuNet. Required for Adult Studio and for normal-mode image input."},

    # ---- Local Face Swap engine & optional enhancer (1.13.0) ----
    {"id": "faceswap_engine", "kind": "faceswap_engine", "name": "Face Swap Engine (GHOST 256 + ONNX Runtime)",
     "size_gb": 0.75, "extract_gb": 1.1,
     "license": "GHOST: Apache-2.0; YuNet: MIT; ArcFace w600k_r50: InsightFace Non-Commercial (personal/research)",
     "tiers": [], "optional": True,
     "note": "Offline photo & video face swap using GHOST 256, OpenCV YuNet, and ArcFace on ONNX Runtime (DirectML/CUDA/CPU). Fits 4 GB GPUs (GTX 1650) and CPU. Non-sexual content only; never available in Adult Studio."},
    {"id": "faceswap_enhancer", "kind": "faceswap_enhancer", "name": "Face Swap Enhancer (GFPGAN v1.4 ONNX)",
     "size_gb": 0.34, "extract_gb": 0.5,
     "license": "Apache-2.0 (with upstream StyleGAN2/DFDNet third-party notices)",
     "tiers": [], "optional": True,
     "note": "Optional 512×512 face restoration for sharper Face Swap results."},

    # ---- Video models (short clips, with clear low-VRAM warnings) ----
    {"id": "vid_wan13b", "kind": "video_model", "family": "wan21", "subdir": "diffusion_models",
     "filename": "Wan2_1-T2V-1_3B_fp8_e4m3fn.safetensors", "name": "Wan 2.1 T2V 1.3B FP8 (short video)",
     "size_gb": 1.47, "license": "Apache-2.0", "tiers": ["vram_4", "vram_6_8", "vram_12", "apple_silicon"],
     "url": "https://huggingface.co/Kijai/WanVideo_comfy/resolve/main/Wan2_1-T2V-1_3B_fp8_e4m3fn.safetensors",
     "sha256": "a913893ce03cd6e3d48853258f4521f054db6d72b59d67359ea0b138d8071812",
     "optional": True,
     "warning": "Video needs heavy VRAM. On 4 GB (GTX 1650) expect 4–10+ minutes per 2-second 480p clip with RAM offload (16 GB+ RAM strongly recommended). On 8 GB+ VRAM expect ~1–3 min.",
     "note": "Small open-weight text-to-video model (480p short clips)."},
    {"id": "vid_ltx2b", "kind": "video_model", "family": "ltxv", "subdir": "checkpoints",
     "filename": "ltx-video-2b-v0.9.6-distilled.safetensors", "name": "LTX-Video 2B Distilled (short video)",
     "size_gb": 4.3, "license": "Lightricks Open License", "tiers": ["vram_6_8", "vram_12", "vram_16plus", "apple_silicon"],
     "url": "https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.6-distilled-04-25.safetensors",
     "optional": True,
     "warning": "Needs ~8 GB+ VRAM for smooth 480p/512p clips; slower with CPU offload on 6 GB cards.",
     "note": "Fast distilled 2B video model supporting text-to-video and image-to-video."},
    # ---- Local Voice (STT + TTS) components (1.17.0) ----
    {"id": "voice_stt_engine", "kind": "voice_stt_engine", "name": "Voice Engine (faster-whisper + Piper TTS)",
     "size_gb": 0.18, "extract_gb": 0.35, "license": "MIT (faster-whisper / Piper)", "tiers": [], "optional": True,
     "note": "Offline speech-to-text (faster-whisper, CPU or CUDA) and neural voice engine (Piper) in an isolated local venv."},
    {"id": "whisper_tiny", "kind": "voice_whisper", "whisper_model": "tiny", "repo": "Systran/faster-whisper-tiny",
     "name": "Whisper Tiny — Offline Speech Recognition", "size_gb": 0.08, "extract_gb": 0.08, "license": "MIT",
     "tiers": ["cpu_only"], "optional": True,
     "note": "Fastest offline STT (~75 MB). Supports English, Hindi & Hinglish on any CPU."},
    {"id": "whisper_base", "kind": "voice_whisper", "whisper_model": "base", "repo": "Systran/faster-whisper-base",
     "name": "Whisper Base — Offline Speech Recognition", "size_gb": 0.15, "extract_gb": 0.15, "license": "MIT",
     "tiers": ["vram_4"], "optional": True,
     "note": "Recommended offline STT (~145 MB) for English, Hindi & Hinglish on 4 GB GPU / 8 GB RAM."},
    {"id": "whisper_small", "kind": "voice_whisper", "whisper_model": "small", "repo": "Systran/faster-whisper-small",
     "name": "Whisper Small — Offline Speech Recognition", "size_gb": 0.47, "extract_gb": 0.47, "license": "MIT",
     "tiers": ["vram_6_8", "vram_12", "vram_16plus", "apple_silicon"], "optional": True,
     "note": "Higher accuracy offline STT (~465 MB) for Hindi & Hinglish on 6+ GB GPU / 16+ GB RAM."},
    {"id": "vosk_en_in", "kind": "voice_vosk", "name": "Vosk Small Indian English (lightweight STT fallback)",
     "size_gb": 0.04, "extract_gb": 0.08, "license": "Apache-2.0", "tiers": [], "optional": True,
     "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip",
     "note": "Ultra-light 36 MB offline CPU fallback if faster-whisper is not used."},
    {"id": "piper_en", "kind": "voice_piper", "voice_id": "en_US-lessac-medium",
     "name": "Piper English Voice (Lessac, offline TTS)", "size_gb": 0.06, "extract_gb": 0.07, "license": "MIT",
     "tiers": [], "optional": True,
     "note": "Clear, natural offline English voice (~63 MB). Windows SAPI & browser speech work even without downloading."},
    {"id": "piper_hi", "kind": "voice_piper", "voice_id": "hi_IN-pratham-medium",
     "name": "Piper Hindi Voice (Pratham, offline TTS)", "size_gb": 0.06, "extract_gb": 0.07, "license": "MIT",
     "tiers": [], "optional": True,
     "note": "Clear offline Hindi neural voice (~63 MB) for Hindi & Devanagari replies."},
]


def comfy_root(install_dir):
    return Path(install_dir) / "ComfyUI"


def component_path(item, install_dir):
    d = Path(install_dir)
    k = item["kind"]
    if k == "safety_classifier":
        from .safety_classifier import classifier_dir
        return classifier_dir(d)
    if k == "faceswap_engine":
        from .faceswap import engine_dir
        return engine_dir(d)
    if k == "faceswap_enhancer":
        from .faceswap import engine_dir, MANIFEST
        return engine_dir(d) / MANIFEST["enhancer"][0]["file"]
    if k == "voice_stt_engine":
        from .voice import voice_dir
        return voice_dir(d) / "venv"
    if k == "voice_whisper":
        from .voice import whisper_model_dir
        return whisper_model_dir(item["whisper_model"], d)
    if k == "voice_vosk":
        from .voice import vosk_model_dir
        return vosk_model_dir(d)
    if k == "voice_piper":
        from .voice import piper_voice_paths
        return piper_voice_paths(item["voice_id"], d)[0]
    if k == "comfy_node":
        return comfy_root(d) / item["dest_rel"]
    if k == "comfyui":
        return comfy_root(d)
    if k in ("image_model", "video_model", "upscale_model"):
        return comfy_root(d) / "models" / item["subdir"] / item["filename"]
    return None


def is_installed(item, install_dir, ollama_models=()):
    k = item["kind"]
    if k == "safety_classifier":
        from . import safety_classifier as SF
        return SF.status(install_dir)["ready"]
    if k == "faceswap_engine":
        from . import faceswap as FS
        return FS.status(install_dir)["ready"]
    if k == "faceswap_enhancer":
        from . import faceswap as FS
        return FS.status(install_dir)["enhancer_ready"]
    if k == "voice_stt_engine":
        from . import voice as VO
        return VO.is_whisper_engine_installed(install_dir)
    if k == "voice_whisper":
        from . import voice as VO
        return VO.is_whisper_model_installed(item["whisper_model"], install_dir)
    if k == "voice_vosk":
        from . import voice as VO
        return VO.is_vosk_installed(install_dir)
    if k == "voice_piper":
        from . import voice as VO
        return VO.is_piper_voice_installed(item["voice_id"], install_dir)
    if k == "ollama":
        return bool(shutil.which("ollama"))
    if k == "ollama_model":
        name = item["ollama_name"]
        return any(m == name or m.startswith(name + ":") for m in (ollama_models or ()))
    p = component_path(item, install_dir)
    if not p:
        return False
    if k == "comfy_node":
        return p.exists() or (comfy_root(install_dir) / "ComfyUI" / item["dest_rel"]).exists()
    if k == "comfyui":
        return (p / "main.py").exists() or (p / "ComfyUI" / "main.py").exists()
    return p.exists() and p.stat().st_size > 1024


def build_plan(hw=None, gpus=None, install_dir=None, include_adult=False, ollama_models=(), gpu_mode="auto", media_gpu_mode="auto"):
    """Build hardware-aware Setup Center plan with sizes up front and disk-space check."""
    hw = hw if hw is not None else HW.detect()
    gpus = gpus if gpus is not None else DV.list_gpus()
    tier = classify_tier(hw, gpus)
    comfy_gpu_plan = DV.plan_comfyui(gpus, gpu_mode=gpu_mode, media_gpu_mode=media_gpu_mode)
    idir = str(install_dir or default_install_dir())
    drives = list_drives()

    # Check free space on the chosen install_dir (or its nearest existing parent)
    probe = Path(idir)
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free_gb = round(shutil.disk_usage(probe).free / 1024 ** 3, 1)
    except Exception:
        free_gb = float((hw.get("disk") or {}).get("free_gb") or 0)

    items = []
    rec_dl = 0.0
    rec_disk = 0.0
    for c in COMPONENTS:
        if c.get("adult_only") and not include_adult:
            continue
        if c["id"] == "comfy_multigpu":
            if not comfy_gpu_plan["offload"].get("needs_multigpu_node") and "offload" not in comfy_gpu_plan["available_modes"]:
                continue
        if c["id"] == "torch_directml":
            if not comfy_gpu_plan.get("needs_directml"):
                continue
        fits = tier["id"] in c["tiers"]
        rec = fits and not c.get("optional") and not c.get("adult_only")
        if c["id"] == "comfy_multigpu":
            rec = bool(comfy_gpu_plan["offload"].get("needs_multigpu_node"))
            fits = True
        elif c["id"] == "torch_directml":
            rec = bool(comfy_gpu_plan.get("needs_directml"))
            fits = True
        elif c["id"] == "safety_classifier":
            rec = bool(include_adult)
            fits = True
        elif c["id"] in ("faceswap_engine", "faceswap_enhancer"):
            rec = False
            fits = True
        inst = is_installed(c, idir, ollama_models)
        it = {**c, "required": bool(c["id"] == "safety_classifier" and include_adult), "fits_tier": fits, "recommended": rec, "installed": inst}
        items.append(it)
        if rec and not inst:
            rec_dl += float(c["size_gb"])
            rec_disk += float(c.get("extract_gb") or c["size_gb"])

    disk_needed = round(rec_disk * 1.25 + 2.0, 1) if rec_disk > 0 else 0.0
    coli_exe = COLI.find_exe()
    return {
        "tier": tier,
        "hardware": {
            "ram_total_gb": hw.get("ram_total_gb"),
            "cpu_name": hw.get("cpu_name"),
            "disk_kind": hw.get("disk_kind") or COLI.disk_kind(str(probe)),
        },
        "gpus": gpus,
        "drives": drives,
        "install_dir": idir,
        "disk_free_gb": free_gb,
        "recommended_download_gb": round(rec_dl, 2),
        "disk_needed_gb": disk_needed,
        "disk_ok": free_gb >= disk_needed,
        "items": items,
        "comfy_gpu_plan": comfy_gpu_plan,
        "colibri": {
            "installed": bool(coli_exe),
            "exe": coli_exe or "",
            "link_only": True,
            "releases_url": COLI.RELEASES_URL,
            "note": "Colibri is optional and never downloaded automatically. Use the official GitHub releases link to install it.",
        },
    }


def check_disk_space(dest_dir, needed_bytes):
    """Refuse to start a download if free disk space is insufficient (adds 512 MB safety buffer)."""
    p = Path(dest_dir)
    probe = p
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    free = shutil.disk_usage(probe).free
    buffer = 512 * 1024 * 1024
    if free < needed_bytes + buffer:
        need_gb = (needed_bytes + buffer) / 1024 ** 3
        free_gb = free / 1024 ** 3
        raise DiskSpaceError(f"Not enough free disk space in {probe}: need {need_gb:.1f} GB, only {free_gb:.1f} GB free. Choose another drive or folder.")
    return free


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


async def download_file(
    url,
    dest_path,
    *,
    expected_sha256="",
    expected_bytes=0,
    civitai_token="",
    progress=None,
    cancel_event=None,
    timeout=120.0,
):
    """Resumable HTTP download with pre-flight disk-space check and SHA-256 verification.
    Uses a `.part` file and `Range: bytes=<offset>-` to resume interrupted downloads."""
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = Path(str(dest) + ".part")
    offset = part.stat().st_size if part.exists() else 0

    headers = {"User-Agent": "JivDesktop/1.12.0"}
    if civitai_token and "civitai.com" in (url or "").lower():
        headers["Authorization"] = f"Bearer {civitai_token.strip()}"

    if expected_bytes > 0:
        check_disk_space(dest.parent, max(0, expected_bytes - offset))

    if offset > 0:
        headers["Range"] = f"bytes={offset}-"

    t0 = time.time()
    written_this_run = 0
    async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(timeout, connect=20.0)) as c:
        async with c.stream("GET", url, headers=headers) as r:
            if r.status_code == 416 and part.exists():
                # Already complete
                total = offset
            elif r.status_code >= 400:
                raise RuntimeError(f"Download failed (HTTP {r.status_code}) for {url}")
            else:
                resumed = (r.status_code == 206 and offset > 0)
                if not resumed:
                    offset = 0
                cl = int(r.headers.get("content-length") or 0)
                total = (offset + cl) if cl else expected_bytes
                if cl > 0:
                    check_disk_space(dest.parent, cl)
                mode = "ab" if resumed else "wb"
                with open(part, mode) as f:
                    async for chunk in r.aiter_bytes(256 * 1024):
                        if cancel_event is not None and cancel_event.is_set():
                            raise asyncio.CancelledError("Download cancelled by user.")
                        f.write(chunk)
                        offset += len(chunk)
                        written_this_run += len(chunk)
                        if progress:
                            dt = max(0.05, time.time() - t0)
                            bps = written_this_run / dt
                            eta = int((total - offset) / bps) if total and bps > 0 and total > offset else 0
                            pct = round(offset / total * 100, 1) if total else 0.0
                            progress({"done_bytes": offset, "total_bytes": total, "pct": pct,
                                      "mb_s": round(bps / 1024 ** 2, 2), "eta_s": eta, "resumed": resumed})

    if expected_sha256:
        got = await asyncio.to_thread(sha256_file, part)
        if got.lower() != expected_sha256.lower():
            try: part.unlink()
            except Exception: pass
            raise ChecksumError(f"SHA-256 mismatch for {dest.name}: expected {expected_sha256[:12]}…, got {got[:12]}…. Corrupt file removed.")

    os.replace(part, dest)
    return {"path": str(dest), "bytes": dest.stat().st_size, "sha256_ok": bool(expected_sha256)}


def _safe_under(root, target):
    r = Path(root).resolve()
    t = Path(target).resolve()
    return t == r or r in t.parents


def uninstall_component(comp_id, install_dir):
    """Delete an installed component cleanly inside install_dir."""
    item = next((c for c in COMPONENTS if c["id"] == comp_id), None)
    if not item:
        return {"ok": False, "error": f"Unknown component: {comp_id}"}
    p = component_path(item, install_dir)
    if not p:
        return {"ok": False, "error": f"{item['name']} is managed externally (use Models page for Ollama models)."}
    if not _safe_under(install_dir, p):
        return {"ok": False, "error": "Refused: path is outside the install folder."}
    if not p.exists():
        return {"ok": True, "removed": False, "detail": "Already removed."}
    try:
        if item["kind"] in ("safety_classifier", "comfyui"):
            from . import safety_classifier as SF
            SF.reset(install_dir)
        if item["kind"] in ("faceswap_engine", "faceswap_enhancer", "comfyui"):
            from . import faceswap as FS
            FS.reset(install_dir)
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
            part = Path(str(p) + ".part")
            if part.exists(): part.unlink()
        return {"ok": True, "removed": True, "path": str(p)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


def comfy_asset_for_tier(tier):
    """Pick the right ComfyUI Windows portable asset name for the GPU vendor."""
    v = (tier or {}).get("gpu_vendor", "")
    if v == "NVIDIA": return "ComfyUI_windows_portable_nvidia_cu126.7z"
    if v == "AMD": return "ComfyUI_windows_portable_amd.7z"
    if v == "Intel": return "ComfyUI_windows_portable_intel.7z"
    return "ComfyUI_windows_portable_nvidia.7z"


def with_safety_dependencies(comp_ids, install_dir, adult_enabled=False):
    """Automatically add the safety classifier to Adult Studio installs and order prerequisites first."""
    from . import safety_classifier as SF
    ids = list(dict.fromkeys(comp_ids or []))
    by_id = {c["id"]: c for c in COMPONENTS}
    media = any(by_id.get(i, {}).get("kind") in ("comfyui", "image_model", "video_model", "upscale_model", "safety_classifier")
                for i in ids)
    adult_pick = any(by_id.get(i, {}).get("adult_only") for i in ids)
    fs_pick = any(i in ("faceswap_engine", "faceswap_enhancer") for i in ids)
    if fs_pick and "faceswap_engine" not in ids:
        from . import faceswap as FS
        if not FS.status(install_dir)["ready"]:
            ids.append("faceswap_engine")
    if (adult_pick or fs_pick or (adult_enabled and (media or SF.comfy_python(install_dir)))) and SF.COMPONENT not in ids:
        # Existing adult users upgrading: any media install, or any setup install once ComfyUI exists,
        # brings in the required classifier.
        if not SF.status(install_dir)["ready"]:
            ids.append(SF.COMPONENT)
    if SF.COMPONENT in ids and not SF.comfy_python(install_dir) and "comfyui" not in ids:
        ids.insert(0, "comfyui")
    if SF.COMPONENT in ids:
        head = (["comfyui"] if "comfyui" in ids else []) + [SF.COMPONENT]
        if "faceswap_engine" in ids:
            head.append("faceswap_engine")
        rest = [i for i in ids if i not in head]
        ids = head + rest
    return ids


_DEP_PROBE = r"""
import importlib.util, importlib.metadata as m, json
need = {"torch":"torch", "transformers":"transformers>=4.40", "safetensors":"safetensors",
        "PIL":"pillow", "numpy":"numpy"}
missing = [pkg for mod, pkg in need.items() if importlib.util.find_spec(mod) is None]
if importlib.util.find_spec("cv2") is None:
    missing.append("opencv-python-headless>=4.8,<5")
constraints = []
for name in ("torch", "torchvision", "torchaudio"):
    try:
        constraints.append(name + "==" + m.version(name))
    except m.PackageNotFoundError:
        pass
print(json.dumps({"missing": missing, "constraints": constraints}))
"""


async def install_safety_classifier(install_dir, job, ev=None):
    """Install/repair the local safety classifier in ComfyUI's own Python environment."""
    import tempfile
    from . import safety_classifier as SF
    py = SF.comfy_python(install_dir)
    if not py:
        raise RuntimeError("Install ComfyUI first; the safety check runs in its Python environment.")
    d = SF.classifier_dir(install_dir)
    d.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(SF.reset, install_dir)
    (d / "installed.json").unlink(missing_ok=True)

    async def run_cmd(args, timeout=1800):
        kw = {"creationflags": NOWIN} if IS_WIN else {}
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.PIPE, **kw)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        if proc.returncode != 0:
            detail = (err or out).decode("utf-8", "replace")[-800:]
            raise RuntimeError(f"Safety check setup command failed (exit {proc.returncode}): {detail}")
        return out.decode("utf-8", "replace")

    probe = json.loads((await run_cmd([py, "-c", _DEP_PROBE], timeout=120)).strip().splitlines()[-1])
    missing = list(probe["missing"])
    if missing:
        check_disk_space(d, 700 * 1024 ** 2)
        with tempfile.TemporaryDirectory() as tmp:
            constraints = Path(tmp) / "constraints.txt"
            constraints.write_text("\n".join(probe["constraints"]) + "\n", "utf-8")
            if "torch" in missing:
                missing.remove("torch")
                await run_cmd([py, "-m", "pip", "install", "--no-input", "torch", "torchvision",
                               "--index-url", "https://download.pytorch.org/whl/cpu"])
            if missing:
                cmd = [py, "-m", "pip", "install", "--no-input", "--disable-pip-version-check"]
                if probe["constraints"]:
                    cmd += ["-c", str(constraints)]
                await run_cmd(cmd + missing)

    for group, files in SF.MANIFEST.items():
        for f in files:
            if ev is not None and ev.is_set():
                raise asyncio.CancelledError("Download cancelled by user.")
            dest = d / group / f["file"]
            if dest.is_file() and await asyncio.to_thread(sha256_file, dest) == f["sha256"]:
                continue
            dest.unlink(missing_ok=True)
            await download_file(f["url"], dest, expected_sha256=f["sha256"], expected_bytes=f["size"],
                                progress=lambda pr: job.update(progress=pr), cancel_event=ev)

    (d / "manifest.json").write_text(json.dumps(SF.MANIFEST, indent=2), "utf-8")
    marker = d / "installed.json"
    marker.write_text(json.dumps({"version": 1, "installed_at": time.time()}), "utf-8")
    try:
        await asyncio.to_thread(SF.request, install_dir, {"action": "ping"})
    except BaseException:
        marker.unlink(missing_ok=True)
        await asyncio.to_thread(SF.reset, install_dir)
        raise
    return d


async def _run_subproc(args, timeout=1800):
    kw = {"creationflags": NOWIN} if IS_WIN else {}
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.PIPE, **kw)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except BaseException:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    if proc.returncode != 0:
        detail = (err or out).decode("utf-8", "replace")[-800:]
        raise RuntimeError(f"Setup command failed (exit {proc.returncode}): {detail}")
    return out.decode("utf-8", "replace")


async def install_faceswap_engine(install_dir, tier, job, ev=None):
    """Install ONNX Runtime (DirectML/CUDA/CPU) and GHOST 256 face-swap models into ComfyUI's Python env."""
    from . import safety_classifier as SF, faceswap as FS
    py = SF.comfy_python(install_dir)
    if not py:
        raise RuntimeError("Install ComfyUI first; Face Swap runs in its Python environment.")
    d = FS.engine_dir(install_dir)
    d.mkdir(parents=True, exist_ok=True)
    await asyncio.to_thread(FS.reset, install_dir)
    (d / "installed.json").unlink(missing_ok=True)

    probe_code = (
        "import importlib.util, json; "
        "need = [m for m in ('onnxruntime','cv2','PIL','numpy') if importlib.util.find_spec(m) is None]; "
        "print(json.dumps(need))"
    )
    missing_mods = json.loads((await _run_subproc([py, "-c", probe_code], timeout=120)).strip().splitlines()[-1])
    pkgs = []
    if "onnxruntime" in missing_mods:
        if IS_WIN and (tier or {}).get("id") != "cpu_only":
            pkgs.append("onnxruntime-directml")
        elif (tier or {}).get("cuda"):
            pkgs.append("onnxruntime-gpu")
        else:
            pkgs.append("onnxruntime")
    if "cv2" in missing_mods:
        pkgs.append("opencv-python-headless>=4.8,<5")
    if "PIL" in missing_mods:
        pkgs.append("pillow")
    if "numpy" in missing_mods:
        pkgs.append("numpy")
    if pkgs:
        check_disk_space(d, 500 * 1024 ** 2)
        await _run_subproc([py, "-m", "pip", "install", "--no-input", "--disable-pip-version-check"] + pkgs)

    for f in FS.MANIFEST["core"]:
        if ev is not None and ev.is_set():
            raise asyncio.CancelledError("Download cancelled by user.")
        dest = d / f["file"]
        if dest.is_file() and await asyncio.to_thread(sha256_file, dest) == f["sha256"]:
            continue
        dest.unlink(missing_ok=True)
        await download_file(f["url"], dest, expected_sha256=f["sha256"], expected_bytes=f["size"],
                            progress=lambda pr: job.update(progress=pr), cancel_event=ev)

    (d / "manifest.json").write_text(json.dumps(FS.MANIFEST, indent=2), "utf-8")
    marker = d / "installed.json"
    marker.write_text(json.dumps({"version": 1, "installed_at": time.time()}), "utf-8")
    try:
        await asyncio.to_thread(FS.request, install_dir, {"action": "ping"})
    except BaseException:
        marker.unlink(missing_ok=True)
        await asyncio.to_thread(FS.reset, install_dir)
        raise
    return d


async def install_faceswap_enhancer(install_dir, job, ev=None):
    """Download and SHA-256-verify the optional GFPGAN v1.4 ONNX enhancer."""
    from . import faceswap as FS
    d = FS.engine_dir(install_dir)
    d.mkdir(parents=True, exist_ok=True)
    f = FS.MANIFEST["enhancer"][0]
    dest = d / f["file"]
    if not (dest.is_file() and await asyncio.to_thread(sha256_file, dest) == f["sha256"]):
        dest.unlink(missing_ok=True)
        await download_file(f["url"], dest, expected_sha256=f["sha256"], expected_bytes=f["size"],
                            progress=lambda pr: job.update(progress=pr), cancel_event=ev)
    return dest



async def install_voice_stt_engine(install_dir, job, ev=None):
    """Create isolated local voice venv and install faster-whisper + piper-tts."""
    from . import voice as VO
    vd = VO.voice_dir(install_dir)
    venv_dir = vd / "venv"
    vd.mkdir(parents=True, exist_ok=True)
    py = VO.voice_venv_python(install_dir)
    if not py:
        job["progress"] = {"pct": 10, "done_bytes": 0, "total_bytes": 0}
        await _run_subproc([sys.executable, "-m", "venv", str(venv_dir)], timeout=180)
        py = VO.voice_venv_python(install_dir)
        if not py:
            raise RuntimeError("Failed to create local voice Python environment.")
    job["progress"] = {"pct": 35, "done_bytes": 0, "total_bytes": 0}
    await _run_subproc([str(py), "-m", "pip", "install", "--no-input", "--upgrade", "faster-whisper", "huggingface_hub"], timeout=900)
    job["progress"] = {"pct": 75, "done_bytes": 0, "total_bytes": 0}
    # Piper TTS is best-effort (Windows SAPI & browser speech work even if piper wheel isn't available on this Python version)
    try:
        await _run_subproc([str(py), "-m", "pip", "install", "--no-input", "piper-tts"], timeout=600)
    except Exception:
        pass
    (vd / "whisper_engine.json").write_text(json.dumps({"installed": True, "python": str(py)}), encoding="utf-8")
    job["progress"] = {"pct": 100, "done_bytes": 0, "total_bytes": 0}
    return venv_dir


async def install_whisper_model(model_name, repo, install_dir, job, ev=None):
    """Download a faster-whisper CTranslate2 model from Hugging Face into <install_dir>/voice/whisper/<model>."""
    from . import voice as VO
    if not VO.is_whisper_engine_installed(install_dir):
        await install_voice_stt_engine(install_dir, job, ev)
    dest = VO.whisper_model_dir(model_name, install_dir)
    dest.mkdir(parents=True, exist_ok=True)
    py = str(VO.voice_venv_python(install_dir) or sys.executable)
    dl_code = (
        "import sys; from huggingface_hub import snapshot_download; "
        "snapshot_download(repo_id=sys.argv[1], local_dir=sys.argv[2], local_dir_use_symlinks=False)"
    )
    job["progress"] = {"pct": 25, "done_bytes": 0, "total_bytes": 0}
    await _run_subproc([py, "-c", dl_code, repo, str(dest)], timeout=1200)
    job["progress"] = {"pct": 100, "done_bytes": 0, "total_bytes": 0}
    return dest


async def install_vosk_model(url, install_dir, job, ev=None):
    """Download and safely extract the lightweight Vosk Indian English model."""
    import zipfile
    from . import voice as VO
    vroot = VO.voice_dir(install_dir) / "vosk"
    vroot.mkdir(parents=True, exist_ok=True)
    zdest = vroot / "vosk_en_in.zip"
    await download_file(url, zdest, progress=lambda pr: job.update(progress=pr), cancel_event=ev)
    root_res = vroot.resolve()
    with zipfile.ZipFile(zdest) as zf:
        for member in zf.namelist():
            dm = (root_res / member).resolve()
            if root_res not in dm.parents and dm != root_res:
                raise RuntimeError(f"Unsafe path in archive: {member}")
        zf.extractall(root_res)
    zdest.unlink(missing_ok=True)
    py = VO.voice_venv_python(install_dir)
    if py:
        try:
            await _run_subproc([str(py), "-m", "pip", "install", "--no-input", "vosk"], timeout=300)
        except Exception:
            pass
    return VO.vosk_model_dir(install_dir)


async def install_piper_voice(voice_id, install_dir, job, ev=None):
    """Download a Piper ONNX voice model and its JSON config."""
    from . import voice as VO
    info = VO.VOICE_TTS_VOICES[voice_id]
    onnx, cfg_json = VO.piper_voice_paths(voice_id, install_dir)
    onnx.parent.mkdir(parents=True, exist_ok=True)
    await download_file(info["onnx_url"], onnx, progress=lambda pr: job.update(progress=pr), cancel_event=ev)
    await download_file(info["json_url"], cfg_json, progress=lambda pr: job.update(progress=pr), cancel_event=ev)
    return onnx


class SetupJobs:
    """Tracks user-initiated Setup Center install jobs with live progress and cancel."""
    def __init__(self):
        self.jobs = {}
        self._cancels = {}

    def get(self, jid):
        return self.jobs.get(jid)

    def latest(self):
        if not self.jobs: return None
        return list(self.jobs.values())[-1]

    def cancel(self, jid):
        ev = self._cancels.get(jid)
        if ev: ev.set(); return True
        return False

    def start_install(self, comp_ids, install_dir, tier, civitai_token="", audit_fn=None, adult_enabled=False,
                      before_ollama=None, ollama_url=""):
        comp_ids = with_safety_dependencies(comp_ids, install_dir, adult_enabled=adult_enabled)
        if before_ollama and "ollama" in comp_ids:
            first = next((n for n, c in enumerate(comp_ids)
                          if any(x["id"] == c and x["kind"] == "ollama_model" for x in COMPONENTS)), None)
            if first is not None and comp_ids.index("ollama") > first:
                comp_ids.remove("ollama")
                comp_ids.insert(first, "ollama")
        total_gb = sum(c["size_gb"] for c in COMPONENTS if c["id"] in comp_ids)
        if total_gb > 0:
            check_disk_space(install_dir, int(total_gb * (1024 ** 3)))
        jid = uuid.uuid4().hex[:10]
        ev = asyncio.Event()
        self._cancels[jid] = ev
        job = {"id": jid, "status": "running", "install_dir": install_dir, "items": list(comp_ids),
               "current": "", "progress": {}, "done": [], "errors": [], "started": time.time()}
        if len(self.jobs) >= 50:
            for old_id in [k for k, v in list(self.jobs.items()) if v.get("status") != "running"][:-40]:
                self.jobs.pop(old_id, None)
        self.jobs[jid] = job

        job["ollama"] = bool(before_ollama)

        async def ollama_component(cid, item):
            from . import ollama_mgr as OM
            engine = item["kind"] == "engine"
            j = OM.new_job("install" if engine else "pull", status="preparing", install_dir=install_dir)
            task = None
            try:
                if not ready["ollama"]:
                    job["ollama"] = False
                    try:
                        if engine and not OM.find_binary() and not await OM.version(ollama_url):
                            await prepare_deferred()
                            j["status"] = "running"
                            await OM.install_job(j, ollama_url, "installer")
                        else:
                            await before_ollama()
                    finally:
                        job["ollama"] = True
                    if j["status"] == "error":
                        raise RuntimeError(j.get("error") or "Ollama installation failed.")
                    ready["ollama"] = True
                if engine:
                    if not OM.find_binary() and not await OM.version(ollama_url):
                        j["status"] = "running"
                        await OM.install_job(j, ollama_url, "installer")
                        if j["status"] != "done":
                            raise RuntimeError(j.get("error") or "Ollama installation failed.")
                else:
                    j.update(kind="pull", model=item["ollama_name"], status="running")
                    task = asyncio.create_task(OM.pull_job(j, ollama_url, item["ollama_name"]))
                    while not task.done():
                        if ev.is_set():
                            task.cancel()
                            try: await task
                            except asyncio.CancelledError: pass
                            raise asyncio.CancelledError()
                        job["progress"] = {"pct": j.get("percent", 0), "done_bytes": j.get("completed", 0),
                                           "total_bytes": j.get("total", 0), "mb_s": round(j.get("speed_mbps", 0), 1)}
                        await asyncio.sleep(0.2)
                    await task
                    if j["status"] != "done":
                        raise RuntimeError(j.get("error") or f"{item['name']} did not finish installing.")
            finally:
                if task is not None and not task.done():
                    task.cancel()
                OM.JOBS.pop(j["id"], None)

        async def prepare_deferred():
            fn = getattr(before_ollama, "deferred", None)
            if fn:
                await fn()
            else:
                await before_ollama()

        ready = {"ollama": False}

        async def run():
            try:
                for cid in comp_ids:
                    if ev.is_set():
                        job["status"] = "cancelled"; break
                    item = next((c for c in COMPONENTS if c["id"] == cid), None)
                    if not item: continue
                    job["current"] = item["name"]
                    job["progress"] = {"pct": 0, "done_bytes": 0, "total_bytes": int(item["size_gb"] * 1024 ** 3)}
                    try:
                        if item.get("adult_only") and "safety_classifier" in comp_ids and "safety_classifier" not in job["done"]:
                            raise RuntimeError("Adult Studio checkpoint was not installed because the required safety check failed to install.")
                        if item["kind"] in ("image_model", "video_model", "upscale_model"):
                            dest = component_path(item, install_dir)
                            await download_file(
                                item["url"], dest,
                                expected_sha256=item.get("sha256") or "",
                                expected_bytes=int(item["size_gb"] * 1024 ** 3),
                                civitai_token=civitai_token,
                                progress=lambda pr: job.update(progress=pr),
                                cancel_event=ev,
                            )
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "comfy_node":
                            import zipfile
                            cdir = comfy_root(install_dir)
                            base = cdir / "ComfyUI" if (cdir / "ComfyUI").exists() else cdir
                            zdest = cdir / f"{item['id']}.zip"
                            await download_file(item["url"], zdest, progress=lambda pr: job.update(progress=pr), cancel_event=ev)
                            target = base / item["dest_rel"]
                            target.parent.mkdir(parents=True, exist_ok=True)
                            parent_res = target.parent.resolve()
                            with zipfile.ZipFile(zdest) as zf:
                                for member in zf.namelist():
                                    dest_m = (parent_res / member).resolve()
                                    if parent_res not in dest_m.parents and dest_m != parent_res:
                                        raise RuntimeError(f"Unsafe path in archive: {member}")
                                zf.extractall(parent_res)
                            extracted = target.parent / "ComfyUI-MultiGPU-main"
                            if extracted.exists() and not target.exists():
                                extracted.rename(target)
                            zdest.unlink(missing_ok=True)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(target)}, "ok")
                        elif item["kind"] == "comfy_pip":
                            cdir = comfy_root(install_dir)
                            py = cdir / "python_embeded" / "python.exe"
                            if not py.exists():
                                py = cdir / "venv" / ("Scripts/python.exe" if platform.system() == "Windows" else "bin/python")
                            if not py.exists():
                                raise RuntimeError("Install ComfyUI first before installing torch-directml.")
                            proc = await asyncio.create_subprocess_exec(
                                str(py), "-m", "pip", "install", "--no-input", item["pip_pkg"],
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                            )
                            await proc.communicate()
                            if proc.returncode != 0:
                                raise RuntimeError(f"pip install {item['pip_pkg']} failed (exit {proc.returncode})")
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "pkg": item["pip_pkg"]}, "ok")
                        elif item["kind"] == "safety_classifier":
                            dest = await install_safety_classifier(install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "faceswap_engine":
                            dest = await install_faceswap_engine(install_dir, tier, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "faceswap_enhancer":
                            dest = await install_faceswap_enhancer(install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "voice_stt_engine":
                            dest = await install_voice_stt_engine(install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "voice_whisper":
                            dest = await install_whisper_model(item["whisper_model"], item["repo"], install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "voice_vosk":
                            dest = await install_vosk_model(item["url"], install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "voice_piper":
                            dest = await install_piper_voice(item["voice_id"], install_dir, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "path": str(dest)}, "ok")
                        elif item["kind"] == "comfyui":
                            await self._install_comfyui(install_dir, tier, job, ev)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "dir": str(comfy_root(install_dir))}, "ok")
                        elif before_ollama and item["kind"] in ("engine", "ollama_model"):
                            await ollama_component(cid, item)
                            job["done"].append(cid)
                            if audit_fn: audit_fn("setup_install", {"id": cid, "dir": install_dir}, "ok")
                        else:
                            # Ollama and ollama_model use existing /api/setup/* wizard endpoints
                            job["done"].append(cid)
                    except asyncio.CancelledError:
                        job["status"] = "cancelled"; break
                    except Exception as e:
                        job["errors"].append({"id": cid, "error": str(e)})
                        if audit_fn: audit_fn("setup_install", {"id": cid, "error": str(e)[:200]}, "error")
                if job["status"] == "running":
                    job["status"] = "error" if job["errors"] and not job["done"] else "done"
            finally:
                job["current"] = ""
                self._cancels.pop(jid, None)

        asyncio.create_task(run())
        return job

    async def _install_comfyui(self, install_dir, tier, job, ev):
        root = comfy_root(install_dir)
        root.mkdir(parents=True, exist_ok=True)
        if IS_WIN:
            asset = comfy_asset_for_tier(tier)
            async with httpx.AsyncClient(timeout=30) as c:
                r = await c.get(COMFY_RELEASE_API, headers={"User-Agent": "JivDesktop/1.12.0"})
                r.raise_for_status()
                rel = r.json()
            a = next((x for x in rel.get("assets", []) if x["name"] == asset), None) or (rel.get("assets") or [None])[0]
            if not a:
                raise RuntimeError("Could not find a ComfyUI Windows portable asset in the latest release.")
            sha = (a.get("digest") or "").replace("sha256:", "")
            arc = root / a["name"]
            await download_file(a["browser_download_url"], arc, expected_sha256=sha, expected_bytes=int(a.get("size") or 0),
                                progress=lambda pr: job.update(progress=pr), cancel_event=ev)
            sevenz = shutil.which("7z") or shutil.which("7zr") or r"C:\Program Files\7-Zip\7z.exe"
            if os.path.exists(sevenz) or shutil.which(sevenz):
                await asyncio.to_thread(subprocess.run, [sevenz, "x", str(arc), f"-o{root}", "-y"], check=True, creationflags=NOWIN)
            else:
                raise RuntimeError(f"Downloaded {arc.name}, but 7-Zip is needed to extract it. Install 7-Zip and extract into {root}.")
        else:
            # Linux / macOS: clone ComfyUI + create venv + install torch matching CUDA or CPU
            check_disk_space(root, 4 * 1024 ** 3)
            if not (root / "main.py").exists():
                await asyncio.to_thread(subprocess.run, ["git", "clone", "--depth", "1", "https://github.com/Comfy-Org/ComfyUI.git", str(root)], check=True)
            venv = root / ".venv"
            if not venv.exists():
                await asyncio.to_thread(subprocess.run, [sys.executable, "-m", "venv", str(venv)], check=True)
            pip = str(venv / "bin" / "pip")
            torch_idx = "https://download.pytorch.org/whl/cu124" if (tier or {}).get("cuda") else "https://download.pytorch.org/whl/cpu"
            await asyncio.to_thread(subprocess.run, [pip, "install", "-q", "torch", "torchvision", "torchaudio", "--index-url", torch_idx], check=True)
            await asyncio.to_thread(subprocess.run, [pip, "install", "-q", "-r", str(root / "requirements.txt")], check=True)
