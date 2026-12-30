"""Jiv 1.10.0: GPU inventory and multi-GPU planning for Colibri, Ollama and llama.cpp.

Detection is best effort on Windows, macOS and Linux. Every GPU gets: name, vendor, memory kind (dedicated / shared),
memory GB, and the backends that can drive it (CUDA, Vulkan, Metal, ROCm).

What the backends really support (from their docs, Dec 2026):
  * Colibri: CUDA multi-GPU `COLI_CUDA=1 COLI_GPUS=0,1` (expert tier spread over CUDA cards). Vulkan: `COLI_VULKAN=1`,
    `COLI_VK_DEV=<index>` primary and `COLI_VK_DEV2=<index>|auto` second device (at most two; experts and, for a partial
    chain, layers). With CUDA on, the CUDA expert tier wins and the Vulkan tier stays off, so an NVIDIA CUDA card and an
    AMD/Intel Vulkan iGPU are NOT combined. There is no split-ratio setting: the second device takes what fits its memory.
  * Ollama: uses every GPU it finds and splits a model that does not fit on one. Visible devices are limited with
    CUDA_VISIBLE_DEVICES (NVIDIA), ROCR_VISIBLE_DEVICES (AMD ROCm) and GGML_VK_VISIBLE_DEVICES (Vulkan). No tensor-split
    setting. Mixed CUDA + Vulkan splitting of one model is not documented.
  * llama.cpp: `--split-mode none|layer|tensor`, `--tensor-split 3,1`, `--device a,b`, `--main-gpu N`. Devices of different
    backends can be listed together, but a slow shared-memory iGPU usually drags the faster card down.
"""
import json, os, platform, re, shutil, subprocess, sys
from pathlib import Path

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
NOWIN = 0x08000000 if IS_WIN else 0

def _run(args, timeout=15):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
                           **({"creationflags": NOWIN} if IS_WIN else {}))
        return r.stdout if r.returncode == 0 else ""
    except Exception:
        return ""

def vendor_of(name):
    n = (name or "").lower()
    if any(k in n for k in ("nvidia", "geforce", "rtx", "gtx", "quadro", "tesla")): return "NVIDIA"
    if any(k in n for k in ("amd", "radeon", "ati ")): return "AMD"
    if any(k in n for k in ("intel", "arc", "iris", "uhd")): return "Intel"
    if "apple" in n or re.match(r"apple m\d", n): return "Apple"
    if "llvmpipe" in n or "lavapipe" in n: return "Software"
    return "Other"

def guess_integrated(name, vendor):
    """Heuristic from the name. Integrated GPUs share system RAM."""
    n = (name or "").lower()
    if vendor == "NVIDIA": return False
    if vendor == "Apple": return True
    if vendor == "Intel":
        return not re.search(r"\barc\b.*\b(a|b)\d{3}|arc\(tm\) (a|b)\d", n) or "iris" in n or "uhd" in n
    if vendor == "AMD":
        # discrete Radeon cards carry a model number (RX 6600, R9, HD ...); APUs are "Radeon Graphics", "Radeon Vega 8 Graphics", "Radeon 780M"
        if re.search(r"\brx\s*\d|\br[579]\b|\bhd\s*\d|pro [a-z]?\d|instinct|firepro", n): return False
        return bool(re.search(r"radeon(\(tm\))? graphics|vega \d|radeon \d{3}m|\d{3}m\b|apu", n)) or "graphics" in n
    return False

def backends_for(vendor, integrated, vulkan_ok=True):
    b = []
    if vendor == "NVIDIA": b.append("CUDA")
    if vendor == "Apple": b.append("Metal")
    if vendor == "AMD" and not IS_WIN and not IS_MAC and shutil.which("rocminfo"): b.append("ROCm")
    if vulkan_ok and vendor in ("NVIDIA", "AMD", "Intel"): b.append("Vulkan")
    return b

def vulkan_available():
    if IS_MAC: return bool(shutil.which("vulkaninfo"))
    if IS_WIN: return os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "vulkan-1.dll"))
    import ctypes.util
    return bool(ctypes.util.find_library("vulkan") or shutil.which("vulkaninfo"))

def vulkan_devices():
    """[(index, name)] in Vulkan enumeration order (what COLI_VK_DEV / GGML_VK_VISIBLE_DEVICES count), if vulkaninfo exists."""
    if not shutil.which("vulkaninfo"): return []
    out = _run(["vulkaninfo", "--summary"], 20)
    res = []
    for m in re.finditer(r"GPU(\d+):\s*\n(?:.*\n)*?\s*deviceName\s*=\s*(.+)", out):
        res.append((int(m.group(1)), m.group(2).strip()))
    return res

def _nvidia():
    from . import hardware as H
    smi = H._nvidia_smi_path()
    if not smi: return []
    out = _run([smi, "--query-gpu=index,name,memory.total,memory.free", "--format=csv,noheader,nounits"])
    res = []
    for line in out.strip().splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) >= 4:
            try: res.append({"index": int(p[0]), "name": p[1], "vendor": "NVIDIA", "mem_gb": round(float(p[2]) / 1024, 1),
                             "free_gb": round(float(p[3]) / 1024, 1), "memory": "dedicated", "source": "nvidia-smi"})
            except ValueError: pass
    return res

def _windows_others(have_names):
    from . import hardware as H
    res = []
    for g in H.merge_win_gpus(H._ps_json(H.WIN_GPU_PS)):
        if any(g["name"] in h or h in g["name"] for h in have_names): continue
        res.append({"name": g["name"], "vendor": g["vendor"], "mem_gb": g.get("vram_gb"), "source": g.get("source")})
    return res

def _linux_others(have_nvidia):
    res = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")) if Path("/sys/class/drm").exists() else []:
        dev = card / "device"
        try: ven = (dev / "vendor").read_text().strip().lower()
        except Exception: continue
        vendor = {"0x10de": "NVIDIA", "0x1002": "AMD", "0x8086": "Intel"}.get(ven, "Other")
        if vendor == "NVIDIA" and have_nvidia: continue
        name = vendor + " GPU"
        lp = shutil.which("lspci")
        if lp:
            try:
                slot = os.path.basename(os.path.realpath(dev))
                for l in _run([lp]).splitlines():
                    if l.startswith(slot.split(":", 1)[-1]) or slot.endswith(l.split()[0]):
                        name = l.split(": ", 1)[-1].strip(); break
            except Exception: pass
        mem = None
        try:
            mem = round(int((dev / "mem_info_vram_total").read_text().strip()) / 1024 ** 3, 1)
        except Exception: pass
        res.append({"name": name, "vendor": vendor, "mem_gb": mem, "source": "sysfs"})
    return res

def _mac():
    out = _run(["system_profiler", "SPDisplaysDataType", "-json"], 25)
    res = []
    try:
        for g in json.loads(out).get("SPDisplaysDataType", []):
            nm = g.get("sppci_model", "GPU")
            apple = platform.machine() == "arm64" or "apple" in nm.lower()
            vram = g.get("spdisplays_vram") or g.get("spdisplays_vram_shared") or ""
            m = re.search(r"(\d+)\s*(MB|GB)", vram)
            mem = (int(m.group(1)) / (1024 if m.group(2) == "MB" else 1)) if m else None
            res.append({"name": nm, "vendor": "Apple" if apple else vendor_of(nm), "mem_gb": round(mem, 1) if mem else None,
                        "memory": "shared" if apple or g.get("spdisplays_vram_shared") else "dedicated", "source": "system_profiler"})
    except Exception: pass
    return res

def list_gpus(mock=None):
    """All GPUs with vendor, memory kind, backends. `mock` (tests) is a list of dicts with name/mem_gb."""
    vk = True if mock is not None else vulkan_available()
    if mock is not None:
        raw = [dict(g) for g in mock]
    else:
        nv = _nvidia()
        raw = list(nv)
        if IS_WIN: raw += _windows_others([g["name"] for g in nv])
        elif IS_MAC: raw = _mac()
        else: raw += _linux_others(bool(nv))
    out = []
    for i, g in enumerate(raw):
        vendor = g.get("vendor") or vendor_of(g.get("name"))
        integ = g.get("integrated")
        if integ is None: integ = g.get("memory") == "shared" or guess_integrated(g.get("name"), vendor)
        mem_kind = "shared" if integ else "dedicated"
        out.append({"id": i, "name": g.get("name") or "GPU", "vendor": vendor, "integrated": bool(integ), "memory": mem_kind,
                    "mem_gb": g.get("mem_gb"), "free_gb": g.get("free_gb"),
                    "backends": g.get("backends") or backends_for(vendor, integ, vk),
                    "label": f"{g.get('name') or 'GPU'} ({'integrated, shared system memory' if integ else 'dedicated memory'}"
                             + (f", {g['mem_gb']:g} GB" if g.get("mem_gb") else "") + ")"})
    # backend ordinals: CUDA counts NVIDIA cards in nvidia-smi order; Vulkan counts in enumeration order (approximated by detection order)
    ci = 0
    for g in out:
        if "CUDA" in g["backends"]: g["cuda_index"] = ci; ci += 1
    vkd = [] if mock is not None else vulkan_devices()
    vi = 0
    for g in out:
        if "Vulkan" in g["backends"]:
            m = next((idx for idx, nm in vkd if nm and (nm in g["name"] or g["name"] in nm)), None)
            g["vk_index"] = m if m is not None else vi; vi += 1
    return out

def _score(g):
    """Rough ranking: dedicated memory first, then memory size."""
    return (0 if g["integrated"] else 1, float(g.get("mem_gb") or 0))

def plan(gpus, backend="auto", mode="auto", devices=None, ratio=None):
    """Decide devices for one backend family.
    backend: colibri | ollama | llamacpp. mode: auto | single | split. devices: list of gpu ids (manual). ratio: e.g. '3,1' (llama.cpp only).
    Returns dict(env, args, chosen, split, notes, supported_split)."""
    gpus = list(gpus or [])
    notes = []
    by_id = {g["id"]: g for g in gpus}
    usable = [g for g in gpus if g["vendor"] != "Software"]
    if not usable:
        return {"backend": backend, "mode": mode, "chosen": [], "split": False, "env": {}, "args": [], "supported_split": False,
                "notes": ["No GPU detected: everything runs on the CPU."], "summary": "CPU only"}
    best = max(usable, key=_score)
    manual = [by_id[i] for i in (devices or []) if i in by_id]
    env, args = {}, []
    split = False; chosen = []
    if backend == "colibri":
        cuda = [g for g in usable if "CUDA" in g["backends"]]
        vk = [g for g in usable if "Vulkan" in g["backends"]]
        if mode == "single" or (mode == "auto" and len(usable) < 2):
            g = manual[0] if manual else best
            chosen = [g]
            if "CUDA" in g["backends"]: env = {"COLI_CUDA": "1", "COLI_GPU": str(g.get("cuda_index", 0))}
            elif "Vulkan" in g["backends"]: env = {"COLI_VULKAN": "1", "COLI_VK_DEV": str(g.get("vk_index", 0))}
            elif "Metal" in g["backends"]: env = {}
        else:
            want = manual if manual else usable
            wc = [g for g in want if "CUDA" in g["backends"]]
            wv = [g for g in want if "Vulkan" in g["backends"] and "CUDA" not in g["backends"]]
            if len(wc) >= 2:
                chosen = sorted(wc, key=_score, reverse=True); split = True
                env = {"COLI_CUDA": "1", "COLI_GPUS": ",".join(str(g.get("cuda_index", 0)) for g in chosen)}
                notes.append("Colibri spreads its expert cache over the CUDA cards (COLI_GPUS).")
            elif len(wv) >= 2 or (len(vk) >= 2 and not wc):
                pool = sorted([g for g in want if "Vulkan" in g["backends"]], key=_score, reverse=True)[:2]
                chosen = pool; split = len(pool) == 2
                env = {"COLI_VULKAN": "1", "COLI_VK_DEV": str(pool[0].get("vk_index", 0))}
                if split: env["COLI_VK_DEV2"] = str(pool[1].get("vk_index", 1))
                notes.append("Colibri uses at most two Vulkan devices: the primary and COLI_VK_DEV2.")
            else:
                # mixed vendors / backends (e.g. NVIDIA CUDA card + AMD/Intel integrated GPU)
                want_vk = [g for g in want if "Vulkan" in g["backends"]]
                if mode == "split" and len(want_vk) >= 2:
                    pool = sorted(want_vk, key=_score, reverse=True)[:2]
                    chosen = pool; split = True
                    env = {"COLI_VULKAN": "1", "COLI_CUDA": "0", "COLI_VK_DEV": str(pool[0].get("vk_index", 0)), "COLI_VK_DEV2": str(pool[1].get("vk_index", 1))}
                    notes.append("Experimental: both GPUs run through Colibri's Vulkan backend (CUDA off), primary plus COLI_VK_DEV2. Colibri cannot mix an NVIDIA CUDA device with an AMD/Intel Vulkan device, "
                                 "because with CUDA on its CUDA expert tier wins and the Vulkan tier stays off. An NVIDIA card is usually slower on Vulkan than on CUDA, and an integrated GPU shares system RAM and is slow, "
                                 "so this split may be no faster than the NVIDIA card alone on CUDA. Use the benchmark to compare.")
                else:
                    g = manual[0] if manual else best
                    chosen = [g]
                    if "CUDA" in g["backends"]: env = {"COLI_CUDA": "1", "COLI_GPU": str(g.get("cuda_index", 0))}
                    elif "Vulkan" in g["backends"]: env = {"COLI_VULKAN": "1", "COLI_VK_DEV": str(g.get("vk_index", 0))}
                    if len(want) >= 2:
                        notes.append("Colibri cannot mix an NVIDIA CUDA device with an AMD/Intel Vulkan device: when CUDA is on, its CUDA expert tier wins and the Vulkan tier stays off. "
                                     "Jiv uses the best single GPU (" + g["name"] + "). Choose Split to try both through Vulkan (experimental).")
        if ratio: notes.append("Colibri has no split-ratio setting: the second device takes what fits in its free memory.")
        supported = True
    elif backend in ("ollama", "llamacpp"):
        groups = {}
        for g in usable:
            key = "CUDA" if "CUDA" in g["backends"] else "ROCm" if "ROCm" in g["backends"] else "Metal" if "Metal" in g["backends"] else "Vulkan" if "Vulkan" in g["backends"] else "CPU"
            groups.setdefault(key, []).append(g)
        if mode == "single":
            g = manual[0] if manual else best; chosen = [g]
        else:
            want = manual if manual else usable
            # split only within one backend family
            fam = {}
            for g in want:
                key = "CUDA" if "CUDA" in g["backends"] else "ROCm" if "ROCm" in g["backends"] else "Metal" if "Metal" in g["backends"] else "Vulkan"
                fam.setdefault(key, []).append(g)
            big = max(fam.values(), key=lambda l: (len(l), max(_score(x) for x in l)))
            if len(big) >= 2 and mode in ("auto", "split"):
                chosen = sorted(big, key=_score, reverse=True); split = True
            elif backend == "llamacpp" and mode == "split" and len(want) >= 2:
                chosen = sorted(want, key=_score, reverse=True); split = True
                notes.append("llama.cpp can list devices of different backends together (--device), so this split is allowed, but it is experimental: "
                             "a shared-memory integrated GPU is usually much slower than a dedicated card and can hold the faster card back. Try a ratio such as 3,1 and compare.")
            else:
                chosen = [manual[0] if manual else best]
                if len(want) >= 2:
                    notes.append("These GPUs are driven by different backends (for example NVIDIA CUDA and an AMD/Intel Vulkan iGPU). "
                                 + ("Ollama does not document splitting one model across CUDA and Vulkan devices. " if backend == "ollama" else "llama.cpp can list devices of different backends, ")
                                 + "A shared-memory integrated GPU is usually much slower than a dedicated card and tends to hold the faster card back, so Jiv picks the best single GPU (" + chosen[0]["name"] + ").")
        if backend == "ollama":
            if chosen:
                fam = "CUDA" if "CUDA" in chosen[0]["backends"] else "ROCm" if "ROCm" in chosen[0]["backends"] else "Vulkan"
                ids = ",".join(str(g.get("cuda_index", g["id"]) if fam == "CUDA" else g.get("vk_index", g["id"])) for g in chosen)
                if fam == "CUDA": env = {"CUDA_VISIBLE_DEVICES": ids}
                elif fam == "ROCm": env = {"ROCR_VISIBLE_DEVICES": ids}
                elif fam == "Vulkan": env = {"GGML_VK_VISIBLE_DEVICES": ids}
            if ratio: notes.append("Ollama has no tensor-split setting; it splits by free memory itself.")
            notes.append("Ollama reads these variables when its server starts, so Ollama must be restarted for a change to apply.")
        else:
            if chosen:
                names = ",".join(("CUDA" + str(g.get("cuda_index", 0))) if "CUDA" in g["backends"] else ("Vulkan" + str(g.get("vk_index", 0))) for g in chosen)
                if split:
                    args = ["--split-mode", "layer", "--device", names]
                    if ratio and re.fullmatch(r"\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)+", str(ratio)): args += ["--tensor-split", str(ratio)]
                else:
                    args = ["--split-mode", "none", "--device", names]
            notes.append("llama.cpp flags apply to llama-server when it is started; Jiv does not start llama-server itself, so copy them into its command line.")
        supported = True
    else:
        return {"backend": backend, "notes": ["unknown backend"], "env": {}, "args": [], "chosen": []}
    return {"backend": backend, "mode": mode, "chosen": [g["id"] for g in chosen], "chosen_names": [g["name"] for g in chosen], "split": split,
            "env": env, "args": args, "supported_split": supported, "notes": notes,
            "summary": ("Split over " + " + ".join(g["name"] for g in chosen)) if split else ("Single GPU: " + chosen[0]["name"] if chosen else "CPU only"),
            "command": " ".join([f"{k}={v}" for k, v in env.items()] + args)}

def apply_env_for_start(cfg, backend):
    """Environment overrides to add when Jiv itself starts a backend. Empty when the user left GPU mode on 'auto' with nothing saved."""
    mode = cfg.get("gpu_mode") or "auto"
    if mode == "auto" and not cfg.get("gpu_devices"): return {}
    try: p = plan(list_gpus(), backend, mode, cfg.get("gpu_devices") or None, cfg.get("gpu_ratio") or None)
    except Exception: return {}
    return dict(p.get("env") or {})


# ---------------- ComfyUI multi-GPU planning (1.12.0) ----------------
def plan_comfyui(gpus=None, gpu_mode="auto", media_gpu_mode="auto", device_ids=None, base_port=8188, is_windows=None):
    """Build a ComfyUI execution plan from detected GPUs and the user's GPU mode.

    Reuses the same device list and Auto/Single/Split setting as chat, plus
    media-specific modes:
      - auto / single: best single GPU (dGPU preferred over iGPU)
      - offload (or gpu_mode='split'): UNet/DiT on primary GPU, CLIP+VAE offloaded
        to secondary CUDA GPU (same-vendor NVIDIA) or CPU RAM donor (mixed vendor)
      - parallel: two ComfyUI instances on base_port and base_port+1, one per GPU
    """
    if gpus is None:
        gpus = list_gpus()
    if is_windows is None:
        is_windows = platform.system() == "Windows"

    req = (media_gpu_mode or "auto").lower()
    if req == "auto" and (gpu_mode or "auto").lower() == "split":
        req = "offload"

    # Sort GPUs: dedicated first, then higher VRAM
    ordered = sorted(gpus, key=lambda g: (0 if not g.get("integrated") else 1, -(g.get("mem_gb") or 0)))
    if not ordered:
        return {
            "effective_mode": "cpu",
            "available_modes": ["single"],
            "instances": [{"port": base_port, "url": f"http://127.0.0.1:{base_port}",
                           "device_name": "CPU", "backend": "cpu",
                           "cli_args": ["--port", str(base_port), "--cpu"], "env": {}}],
            "offload": {"enabled": False, "unet_device": "cpu", "clip_device": "cpu",
                        "vae_device": "cpu", "donor_device": "cpu", "needs_multigpu_node": False},
            "needs_directml": False,
            "mixed_vendors": False,
            "explanation": "No GPU detected. ComfyUI will run on CPU.",
            "warning": "",
        }

    primary = ordered[0]
    secondary = ordered[1] if len(ordered) > 1 else None
    nvidia_gpus = [g for g in ordered if g.get("vendor") == "NVIDIA"]
    amd_intel_gpus = [g for g in ordered if g.get("vendor") in ("AMD", "Intel")]
    mixed = bool(secondary and primary.get("vendor") != secondary.get("vendor"))
    apple = primary.get("vendor") == "Apple"

    def _inst_args(gpu, port, cuda_idx=0, dml_idx=0):
        args = ["--port", str(port), "--disable-auto-launch"]
        vram = float(gpu.get("mem_gb") or 0)
        if vram and vram <= 4.5 and not apple:
            args.append("--lowvram")
        elif vram and vram <= 8.0 and not apple:
            args.append("--normalvram")
        if gpu.get("vendor") == "NVIDIA":
            args += ["--cuda-device", str(cuda_idx)]
            backend = "cuda"
        elif apple:
            backend = "mps"
        elif is_windows and gpu.get("vendor") in ("AMD", "Intel"):
            args += ["--directml", str(dml_idx)]
            backend = "directml"
        else:
            backend = "vulkan"
        return {"port": port, "url": f"http://127.0.0.1:{port}",
                "device_name": gpu.get("name", "GPU"), "vendor": gpu.get("vendor", ""),
                "integrated": bool(gpu.get("integrated")), "mem_gb": gpu.get("mem_gb"),
                "backend": backend, "cli_args": args, "env": {}}

    # Determine which modes actually work on this hardware
    available = ["single"]
    if len(nvidia_gpus) >= 2:
        available += ["offload", "parallel"]
    elif mixed and primary.get("vendor") == "NVIDIA" and is_windows:
        # Mixed NVIDIA dGPU + AMD/Intel iGPU on Windows:
        # - Offload uses CPU DRAM donor for CLIP/VAE (CUDA process cannot address DirectML iGPU)
        # - Parallel runs two separate processes: CUDA on dGPU + DirectML on iGPU
        available += ["offload", "parallel"]
    elif len(amd_intel_gpus) >= 2 and is_windows:
        available += ["parallel"]
    elif not apple and (primary.get("mem_gb") or 0) <= 8.0:
        # Single low-VRAM card can still offload CLIP/VAE to CPU RAM via MultiGPU node
        available += ["offload"]

    eff = req if req in available else "single"
    explanation = ""
    warning = ""
    needs_directml = False
    offload = {"enabled": False, "unet_device": "cuda:0", "clip_device": "cuda:0",
               "vae_device": "cuda:0", "donor_device": "cpu", "needs_multigpu_node": False}

    if eff == "single":
        inst = _inst_args(primary, base_port, cuda_idx=0, dml_idx=0)
        needs_directml = inst["backend"] == "directml"
        instances = [inst]
        if mixed:
            explanation = (f"Defaulting to your dedicated GPU ({primary['name']}) alone. "
                           f"Your integrated {secondary['name']} uses shared system RAM and a different driver (DirectML vs CUDA), "
                           f"so Single GPU is the fastest and most reliable choice for individual images.")
        else:
            explanation = f"Running ComfyUI on {primary['name']} ({inst['backend'].upper()})."

    elif eff == "offload":
        if len(nvidia_gpus) >= 2:
            inst = _inst_args(nvidia_gpus[0], base_port, cuda_idx=0)
            # Keep both CUDA devices visible for ComfyUI-MultiGPU
            inst["cli_args"] = ["--port", str(base_port), "--disable-auto-launch", "--cuda-device", "all"]
            instances = [inst]
            offload = {"enabled": True, "unet_device": "cuda:0", "clip_device": "cuda:1",
                       "vae_device": "cuda:1", "donor_device": "cuda:1", "needs_multigpu_node": True}
            explanation = (f"Offload mode: UNet/DiT on {nvidia_gpus[0]['name']} (cuda:0); "
                           f"CLIP text encoder and VAE on {nvidia_gpus[1]['name']} (cuda:1) via ComfyUI-MultiGPU.")
        else:
            inst = _inst_args(primary, base_port, cuda_idx=0)
            instances = [inst]
            offload = {"enabled": True, "unet_device": "cuda:0", "clip_device": "cpu",
                       "vae_device": "cpu", "donor_device": "cpu", "needs_multigpu_node": True}
            explanation = (f"Offload mode: UNet/DiT stays on {primary['name']} (cuda:0), while CLIP and VAE offload "
                           f"to system RAM (CPU) via ComfyUI-MultiGPU to free VRAM for larger models/latents.")
            if mixed:
                warning = (f"CUDA and DirectML cannot share one PyTorch process, so {secondary['name']} cannot be used "
                           f"as a direct CUDA offload target. Offloading CLIP/VAE to system RAM still frees VRAM on {primary['name']}.")

    else:  # parallel
        if len(nvidia_gpus) >= 2:
            instances = [
                _inst_args(nvidia_gpus[0], base_port, cuda_idx=0),
                _inst_args(nvidia_gpus[1], base_port + 1, cuda_idx=1),
            ]
            explanation = (f"Parallel mode: two ComfyUI instances — {nvidia_gpus[0]['name']} on :{base_port} "
                           f"and {nvidia_gpus[1]['name']} on :{base_port + 1}. Jiv's queue sends jobs to both.")
        elif mixed and primary.get("vendor") == "NVIDIA" and is_windows:
            i0 = _inst_args(primary, base_port, cuda_idx=0)
            i1 = _inst_args(secondary, base_port + 1, dml_idx=1)
            needs_directml = True
            instances = [i0, i1]
            explanation = (f"Parallel mode (mixed vendors): {primary['name']} (CUDA) on :{base_port} "
                           f"+ {secondary['name']} (DirectML) on :{base_port + 1}.")
            warning = (f"Experimental on mixed GPUs: {secondary['name']} is an integrated GPU using shared RAM via DirectML "
                       f"(typically 4–10× slower than {primary['name']}). A single image is not faster, and memory pressure increases; "
                       f"only batch queues of multiple images see a small throughput gain (~10–25%).")
        else:
            i0 = _inst_args(ordered[0], base_port, dml_idx=0)
            i1 = _inst_args(ordered[1], base_port + 1, dml_idx=1)
            needs_directml = (i0["backend"] == "directml" or i1["backend"] == "directml")
            instances = [i0, i1]
            explanation = f"Parallel mode: {ordered[0]['name']} on :{base_port} + {ordered[1]['name']} on :{base_port + 1}."

    return {
        "effective_mode": eff,
        "available_modes": available,
        "instances": instances,
        "offload": offload,
        "needs_directml": needs_directml,
        "mixed_vendors": mixed,
        "primary_gpu": primary.get("name", ""),
        "secondary_gpu": secondary.get("name", "") if secondary else "",
        "explanation": explanation,
        "warning": warning,
    }
