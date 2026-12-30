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
