"""Jiv 1.10.0: Colibri provider support (https://github.com/JustVugg/colibri, Apache-2.0).

Facts this module relies on (Colibri docs/api.md, docs/SETTINGS.md, docs/install.md, c/openai_server.py, read at v2.4.0):
  * `coli serve` / `colibri launch` expose an OpenAI-compatible HTTP API: GET /v1/models, GET /v1/models/{id},
    POST /v1/chat/completions (JSON or SSE streaming, usage, max_tokens, temperature, top_p, stop), POST /v1/completions.
  * Default bind 127.0.0.1, default port 8000 (the chat page is on port + 790). Base URL for clients: http://localhost:8000/v1
  * No API key by default; if COLI_API_KEY / --api-key is set, `Authorization: Bearer <key>` (or `x-api-key`) is required (401 otherwise).
  * /v1/models lists the ONE served model: {"object":"list","data":[{"id","object":"model","owned_by":"colibri",...}]}.
  * Every response carries the HTTP header `Server: colibri` (used to tell Colibri apart from vLLM, which also defaults to 8000).
  * GET /health is public: 200 {"status":"ok"} when ready, 503 {"status":"restarting"|"engine_down"} while the engine (re)loads.
  * Tool calls (OpenAI `tools`) work on GLM, DeepSeek V4, Kimi K3, MiMo and Qwen3.6/3.8 engines; Inkling and OLMoE answer HTTP 400,
    which Jiv already treats as "no native tools" and falls back to its JSON text tool format.
  * Reasoning arrives as `reasoning_content` deltas (kept apart from the answer).
  * One generation at a time; other requests queue (": waiting in the queue" SSE comments).
Nothing here downloads or bundles Colibri.
"""
import asyncio, json, os, platform, shutil, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlparse
import httpx

DEFAULT_PORT = 8000
DEFAULT_URL = "http://127.0.0.1:8000/v1"
PROBE_PORTS = (8000, 8001, 8002, 8080)      # 8000 is the default; launch moves up when the port is taken
RELEASES_URL = "https://github.com/JustVugg/colibri/releases/latest"
REPO_URL = "https://github.com/JustVugg/colibri"
MIN_MEM_GB = 16.0        # RAM + VRAM combined, "about 16 GB to start" (the large MoE models say "from 16 GB")
MIN_DISK_GB = 22.0       # docs/guide.md: 22 GB free for the smallest model
COMFY_DISK_GB = 60.0

def norm_url(url):
    """'localhost:8000' / 'http://x:8000' / 'http://x:8000/v1/' -> 'http://x:8000/v1'."""
    u = (url or "").strip().rstrip("/")
    if not u: return DEFAULT_URL
    if not u.startswith(("http://", "https://")): u = "http://" + u
    if not u.endswith("/v1"): u += "/v1"
    return u

def root_of(url): return norm_url(url)[:-3]

def is_colibri_url(base_url, cfg=None):
    """True when base_url is the configured Colibri URL, or was detected as Colibri earlier in this process."""
    b = norm_url(base_url) if base_url else ""
    if not b: return False
    if cfg is not None and (cfg.get("provider") == "colibri") and norm_url(cfg.get("colibri_url") or DEFAULT_URL) == b: return True
    return b in KNOWN

KNOWN = set()          # base urls (.../v1) that answered as Colibri
GPU_ENV = {}         # 1.10.0: extra environment for a Colibri that Jiv starts (GPU choice)
_health_cache = {}

def _headers(key):
    h = {"Accept": "application/json"}
    if key: h["Authorization"] = f"Bearer {key}"
    return h

def _is_colibri_headers(r):
    return (r.headers.get("server") or "").lower().startswith("colibri")

async def probe(url, key="", timeout=2.5, client=None):
    """Identify what listens at `url`. Never raises. Returns a dict:
    {url, reachable, colibri, state: ready|loading|needs_key|not_colibri|unreachable, models:[...], arch, detail}"""
    base = norm_url(url); root = base[:-3]
    out = {"url": base, "reachable": False, "colibri": False, "state": "unreachable", "models": [], "arch": None, "detail": "", "needs_key": False}
    own = client is None
    c = client or httpx.AsyncClient(timeout=timeout)
    try:
        try:
            h = await c.get(root + "/health", headers=_headers(key))
        except Exception as e:
            out["detail"] = f"{type(e).__name__}"; return out
        out["reachable"] = True
        hdr = _is_colibri_headers(h)
        try: hj = h.json()
        except Exception: hj = {}
        try:
            m = await c.get(base + "/models", headers=_headers(key))
        except Exception:
            m = None
        if m is not None:
            hdr = hdr or _is_colibri_headers(m)
            if m.status_code == 401:
                out["needs_key"] = True
                if hdr:
                    out.update(colibri=True, state="needs_key", detail="Colibri is running but needs its API key.")
                else:
                    out.update(state="needs_key", detail="The server on this address needs an API key.")
                return out
        models, owned = [], False
        if m is not None and m.status_code == 200:
            try:
                data = m.json().get("data") or []
                models = [d.get("id") for d in data if isinstance(d, dict) and d.get("id")]
                owned = any(isinstance(d, dict) and d.get("owned_by") == "colibri" for d in data)
            except Exception: pass
        if not (hdr or owned):
            out.update(state="not_colibri", detail="Something answers here, but it is not Colibri."); return out
        KNOWN.add(base)
        out.update(colibri=True, models=models, arch=(hj or {}).get("arch") if isinstance(hj, dict) else None)
        if h.status_code == 503:
            st = (hj or {}).get("status") if isinstance(hj, dict) else ""
            out.update(state="loading", detail="Colibri is running but the model is still loading." if st != "engine_down" else "Colibri's engine is down.")
        elif h.status_code == 200:
            out.update(state="ready", detail="Colibri is ready." + ("" if models else " No chat model is listed."))
        else:
            out.update(state="ready", detail=f"Colibri answered /health with HTTP {h.status_code}.")
        return out
    finally:
        if own: await c.aclose()

async def detect(custom_url="", key="", ports=PROBE_PORTS, timeout=2.0):
    """Look for a running Colibri: the custom URL first (if given), then the default port and the next ports."""
    urls = []
    if custom_url: urls.append(norm_url(custom_url))
    for p in ports:
        u = f"http://127.0.0.1:{p}/v1"
        if u not in urls: urls.append(u)
    async with httpx.AsyncClient(timeout=timeout) as c:
        res = await asyncio.gather(*(probe(u, key, timeout, c) for u in urls))
    found = [r for r in res if r["colibri"]]
    return {"found": found, "checked": res, "best": found[0] if found else None}

async def health(base_url, key="", timeout=3.0, max_age=4.0):
    """Cached probe (a few seconds) used before chat requests to show a 'loading model' status."""
    b = norm_url(base_url); now = time.time()
    hit = _health_cache.get(b)
    if hit and now - hit[0] < max_age: return hit[1]
    r = await probe(b, key, timeout)
    _health_cache[b] = (now, r)
    return r

# ------------------------------------------------------------------ timeouts
def chat_timeout(cfg, base_url):
    """Read timeout for a chat request. Colibri can be slow (disk streaming, queueing, model loading), so it gets a generous one."""
    normal = float(cfg.get("stall_timeout", 180) or 180)
    if cfg.get("provider") == "colibri" or is_colibri_url(base_url, cfg):
        return max(normal, float(cfg.get("colibri_timeout", 900) or 900))
    return normal

# ------------------------------------------------------------------ hardware
# Colibri's own figures (README "Models": "From N GB is the memory to start the model, RAM and graphics card together";
# docs/guide.md model tables: download size and RAM "minimum / comfortable"). Informational only: nothing is ever blocked.
MODEL_REQS = [   # (regex on the model id, label, memory to start GB (RAM+VRAM), comfortable GB or None, disk GB or None, streams from disk)
    (r"kimi", r"Kimi K3", 32, None, 466, True),
    (r"inkling[-_ ]?2[-_ ]?mini[-_ ]?iq2|inkling2-mini-iq2", "Inkling-2-Mini IQ2", 4, 12, 9, False),
    (r"inkling[-_ ]?2[-_ ]?mini", "Inkling-2-Mini", 4, 21, 18, False),
    (r"inkling", "Inkling", 25, 128, 514, True),
    (r"qwen[-_ ]?4|qwen4", "Qwen4-35B-A3B", 8, 28, 37, False),
    (r"qwen[-_ ]?3[._-]?8[-_ ]?27b.*iq2|qwen38-27b-iq2", "Qwen3.8-27B IQ2", 10, 12, 9, False),
    (r"qwen[-_ ]?3[._-]?8[-_ ]?27b|qwen38-27b", "Qwen3.8-27B", 10, 24, 18, False),
    (r"flash[-_ ]?next.*iq|flash-next-iq", "Qwen3.8-Flash-Next (low-bit)", 16, 54, 80, True),
    (r"flash[-_ ]?next", "Qwen3.8-Flash-Next", 16, 32, 186, True),
    (r"coder.*q3|coder-q3", "Qwen3-Coder-30B Q3", 7, 15, 14, False),
    (r"coder", "Qwen3-Coder-30B", 7, 18, 18, False),
    (r"qwen[-_ ]?3[._-]?6|qwen36", "Qwen3.6-35B-A3B", 10, 20, 23, False),
    (r"qwen[-_ ]?3[._-]?5[-_ ]?9b", "Qwen3.5-9B", 7, 9, 6, False),
    (r"qwen[-_ ]?3[._-]?5[-_ ]?[0-4]", "Qwen3.5 small", 3, 7, 3, False),
    (r"bonsai.*27b", "Ternary-Bonsai 27B", 10, 12, 8, False),
    (r"bonsai", "Ternary-Bonsai small", 3, 6, 3, False),
    (r"flint.*q3", "Flint Q3", 7, 21, 18, False),
    (r"flint", "Flint", 7, 28, 25, False),
    (r"deepseek[-_ ]?v?4|deepseek4|dsv4", "DeepSeek V4 Flash", 16, 32, 167, True),
    (r"glm", "GLM-5.x", 16, 24, 330, True),
    (r"mimo", "MiMo-V2.6", 16, 52, 172, True),
    (r"olmoe", "OLMoE", 2, None, 4, False),
    (r"qwen[-_ ]?3[-_ ]?[0-9.]+b", "Qwen3 small", 2, 6, 3, False),
]
GENERAL_MIN_GB = 8.0     # docs/guide.md: "a computer with 8 GB of RAM at the very least (16 GB or more is better)"
GENERAL_DISK_GB = 22.0   # docs/guide.md: 22 GB free for the smallest model

def model_requirements(model):
    m = (model or "").lower()
    for rx, label, start, comfy, disk, stream in MODEL_REQS:
        if re.search(rx, m):
            return {"known": True, "label": label, "start_gb": float(start), "comfortable_gb": comfy, "disk_gb": disk, "streams": stream}
    return {"known": False, "label": model or "Colibri (no model chosen)", "start_gb": GENERAL_MIN_GB, "comfortable_gb": 16.0,
            "disk_gb": GENERAL_DISK_GB, "streams": None}

import re

def _linux_disk_kind(path):
    try:
        src = ""
        best = ""
        for line in Path("/proc/mounts").read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2 and str(path).startswith(parts[1]) and len(parts[1]) >= len(best):
                best, src = parts[1], parts[0]
        if not src.startswith("/dev/"): return "unknown", ""
        dev = os.path.realpath(src).split("/")[-1]
        base = re.sub(r"p?\d+$", "", dev) if not dev.startswith("nvme") else re.sub(r"p\d+$", "", dev)
        if dev.startswith("nvme"): return "ssd", "NVMe"
        rot = Path(f"/sys/block/{base}/queue/rotational")
        if rot.exists(): return ("hdd" if rot.read_text().strip() == "1" else "ssd"), base
    except Exception: pass
    return "unknown", ""

def _win_disk_kind(path):
    try:
        from . import hardware as H
        drive = (os.path.splitdrive(str(Path(path).resolve()))[0] or "C:")[0]
        rows = H._ps_json(f"Get-Partition -DriveLetter {drive} | Get-Disk | Get-PhysicalDisk | Select-Object FriendlyName,MediaType,BusType")
        if rows:
            r = rows[0]; mt = str(r.get("MediaType") or "").lower(); bus = str(r.get("BusType") or "")
            kind = "ssd" if mt == "ssd" else "hdd" if mt == "hdd" else "unknown"
            return kind, ("NVMe" if bus.lower() == "nvme" else bus)
    except Exception: pass
    return "unknown", ""

def _mac_disk_kind(path):
    try:
        from . import hardware as H
        out = H._run(["diskutil", "info", str(path)])
        m = re.search(r"Solid State:\s*(Yes|No)", out)
        proto = re.search(r"Protocol:\s*(.+)", out)
        bus = (proto.group(1).strip() if proto else "")
        if m: return ("ssd" if m.group(1) == "Yes" else "hdd"), bus
        if "nvme" in bus.lower() or "apple fabric" in bus.lower(): return "ssd", bus
    except Exception: pass
    return "unknown", ""

def disk_kind(path=None):
    """('ssd'|'hdd'|'unknown', bus label) for the disk that holds `path`. Best effort on Windows, macOS and Linux."""
    path = str(path or Path.home())
    if sys.platform == "win32": return _win_disk_kind(path)
    if sys.platform == "darwin": return _mac_disk_kind(path)
    return _linux_disk_kind(path)

def hardware_check(hw=None, model="", disk_path=None):
    """Compare THIS machine (detected at runtime) with Colibri's requirements for `model`.
    Informational only: returns heads-ups and suggestions, never blocks anything. `hw` lets tests inject a machine."""
    injected = hw is not None
    if hw is None:
        from . import hardware as H
        try: hw = H.detect()
        except Exception: hw = {}
        if disk_path:
            try: hw = {**hw, "disk": H.disk(disk_path)}
            except Exception: pass
    ram = float(hw.get("ram_total_gb") or 0)
    vram = 0.0; names = []; unified = False
    for g in hw.get("gpus") or []:
        names.append(g.get("name") or "GPU")
        if g.get("unified_memory"): unified = True; continue      # Apple unified memory is already counted as RAM
        v = g.get("vram_gb")
        if v: vram = max(vram, float(v))
    disk = hw.get("disk") or {}
    free = float(disk.get("free_gb") or 0)
    if "disk_kind" in hw: kind, bus = hw.get("disk_kind") or "unknown", hw.get("disk_bus", "")
    elif injected: kind, bus = "unknown", ""
    else:
        try: kind, bus = disk_kind(disk.get("path") or None)
        except Exception: kind, bus = "unknown", ""
    total = round(ram + vram, 1)
    req = model_requirements(model)
    heads = []
    level = "ok"
    if ram or vram:
        if total < req["start_gb"]:
            level = "below"
            heads.append({"kind": "memory", "level": "below",
                          "text": f"About {ram:g} GB RAM + {vram:g} GB VRAM = {total:g} GB. {req['label']} needs about {req['start_gb']:g} GB "
                                  "(RAM and graphics card together) to start.",
                          "suggestion": "Add RAM, or pick a smaller model" + (" (Colibri lists models that start from 2-8 GB)." if req["start_gb"] > 4 else ".")})
        elif req.get("comfortable_gb") and total < float(req["comfortable_gb"]):
            level = "tight"
            heads.append({"kind": "memory", "level": "tight",
                          "text": f"About {total:g} GB RAM + VRAM is enough to start {req['label']}, but Colibri lists about {float(req['comfortable_gb']):g} GB as comfortable.",
                          "suggestion": "Close other programs, or pick a smaller model if answers are slow."})
    if free and req.get("disk_gb") and free < float(req["disk_gb"]) + 5:
        if level == "ok": level = "tight"
        heads.append({"kind": "disk", "level": "tight" if free >= GENERAL_DISK_GB else "below",
                      "text": f"{free:g} GB free on {disk.get('path', 'the disk')}; {req['label']} takes about {float(req['disk_gb']):g} GB on disk.",
                      "suggestion": "Free up disk space, put the model on a bigger drive, or pick a smaller model."})
        if free < GENERAL_DISK_GB: level = "below"
    if kind == "hdd":
        if level == "ok": level = "tight"
        heads.append({"kind": "drive", "level": "tight",
                      "text": "The disk looks like a hard disk (HDD), not an SSD." + (" This model streams its experts from disk, so the disk sets the speed." if req.get("streams") else ""),
                      "suggestion": "Use a fast SSD (NVMe is best) for Colibri's models if you can."})
    return {"ram_gb": round(ram, 1), "vram_gb": round(vram, 1), "combined_gb": total, "unified_memory": unified, "gpus": names,
            "disk_free_gb": round(free, 1), "disk_path": disk.get("path", ""), "disk_kind": kind, "disk_bus": bus,
            "model": model or "", "requirements": req, "level": level, "heads_up": heads, "blocking": False,
            "summary": {"ok": "This computer meets Colibri's figures for this model.",
                        "tight": "This computer can run Colibri, but it may be tight or slow for this model.",
                        "below": "This computer is below Colibri's figures for this model. You can still try; Jiv does not block anything."}[level]}

# ------------------------------------------------------------------ installed command + optional start
def find_exe():
    """Path of an installed `colibri` (or `coli`) command, or None. Looks on PATH and in the installer's folders."""
    for n in ("colibri", "coli"):
        p = shutil.which(n)
        if p: return p
    home = Path.home(); cands = [home / ".local" / "bin" / "colibri", home / ".local" / "bin" / "coli"]
    la = os.environ.get("LOCALAPPDATA")
    if la:
        cands += [Path(la) / "colibri" / "bin" / "colibri.exe", Path(la) / "colibri" / "bin" / "colibri.cmd", Path(la) / "colibri" / "bin" / "coli.exe"]
    for c in cands:
        if c.exists(): return str(c)
    return None

def setup_home():
    e = os.environ.get("COLI_SETUP_HOME")
    if e: return Path(e).expanduser()
    if sys.platform == "win32": return Path(os.environ.get("LOCALAPPDATA") or home_appdata()) / "colibri"
    if sys.platform == "darwin": return Path.home() / "Library" / "Application Support" / "colibri"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "colibri"

def home_appdata(): return str(Path.home() / "AppData" / "Local")

def last_launch():
    """The choices of the last `colibri launch` (setup.json -> "launch"), or None. Read-only."""
    try:
        d = json.loads((setup_home() / "setup.json").read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except Exception:
        return None

def start_plan():
    """What 'Start Colibri' would run, without running it."""
    exe = find_exe()
    cfg = last_launch() or {}
    launched = bool(cfg.get("launch"))
    configured = bool(cfg.get("port")) and bool(cfg.get("model") or cfg.get("model_dir"))
    if not exe:
        return {"installed": False, "can_start": False, "exe": None, "args": [], "why": "Colibri is not installed on this computer (no `colibri` command found)."}
    if launched:
        return {"installed": True, "can_start": True, "exe": exe, "args": ["launch", "--again", "--no-tui"], "why": "Repeats your last `colibri launch` (same model, no questions)."}
    if configured:
        return {"installed": True, "can_start": True, "exe": exe, "args": ["start", "--background", "--no-browser", "--no-ui"], "why": "Starts what `coli setup` configured."}
    return {"installed": True, "can_start": False, "exe": exe, "args": [],
            "why": "Colibri is installed but no model has been launched yet. Open a terminal and run `colibri launch` once to choose and download a model; after that this button can start it again."}

_started = {"proc": None, "at": 0, "cmd": ""}

def start():
    """Run the planned start command (only called from the user's button click). Never adds --yes, so nothing is downloaded without asking."""
    plan = start_plan()
    if not plan["can_start"]: return {"ok": False, **plan}
    p = _started["proc"]
    if p is not None and p.poll() is None: return {"ok": True, "already": True, "cmd": _started["cmd"], **plan}
    kw = {}
    if sys.platform == "win32": kw["creationflags"] = 0x08000000 | 0x00000200     # no window, new process group
    else: kw["start_new_session"] = True
    if GPU_ENV:   # 1.10.0: device choice from Settings (set by the server); Colibri reads COLI_CUDA / COLI_GPUS / COLI_VULKAN / COLI_VK_DEV*
        kw["env"] = {**os.environ, **GPU_ENV}
    log = setup_home(); 
    try: log.mkdir(parents=True, exist_ok=True); out = open(log / "jiv-colibri-start.log", "ab")
    except Exception: out = subprocess.DEVNULL
    cmd = [plan["exe"]] + plan["args"]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **kw)
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", **plan}
    _started.update(proc=proc, at=time.time(), cmd=" ".join([Path(plan["exe"]).name] + plan["args"]))
    return {"ok": True, "pid": proc.pid, "cmd": _started["cmd"], **plan}

def start_status():
    p = _started["proc"]
    return {"started": p is not None, "running": bool(p is not None and p.poll() is None), "exit_code": None if p is None else p.poll(), "cmd": _started["cmd"]}

GUIDE = {
    "releases": RELEASES_URL, "repo": REPO_URL,
    "steps": [
        "Install Colibri from the official GitHub releases (desktop app), or with the terminal installer: Windows PowerShell `irm https://github.com/JustVugg/colibri/releases/latest/download/install.ps1 | iex`, Linux/macOS `curl -fsSL https://github.com/JustVugg/colibri/releases/latest/download/install.sh | sh`.",
        "Open a terminal and run `colibri launch`. It asks which model to use, where to put it and who may use it, then downloads and serves it. `coli serve` also works if you built from source.",
        "Colibri serves an OpenAI-compatible API on http://127.0.0.1:8000/v1 by default. Press Detect here, pick the model and press Use.",
        "If you set an API key for Colibri (COLI_API_KEY), paste it into the key box. On this computer Colibri needs no key by default.",
    ],
    "note": "Jiv never downloads or bundles Colibri or its models.",
}
