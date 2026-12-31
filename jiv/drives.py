"""Jiv 1.15.1: explicit drive selection before every model or component install."""
import ctypes, hashlib, json, os, secrets, shutil, subprocess, sys, threading, time
from pathlib import Path

from . import colibri as COLI

GB = 1024 ** 3
IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
TOKENS: dict = {}
LOCK = threading.RLock()
_KIND_CACHE: dict = {}


class DriveError(ValueError):
    pass


def existing(path):
    p = Path(path).expanduser()
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


def norm(path):
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


def same(a, b):
    return bool(a) and bool(b) and norm(a) == norm(b)


def within(path, root):
    try:
        p, r = norm(path), norm(root)
        return os.path.commonpath([p, r]) == r
    except ValueError:
        return False


def _unescape(s):
    import re
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)


def _kind(path):
    now = time.time()
    hit = _KIND_CACHE.get(path)
    if hit and now - hit[0] < 300:
        return hit[1]
    k = COLI.disk_kind(path)[0]
    _KIND_CACHE[path] = (now, k)
    return k


def _windows_kinds():
    """One PowerShell call for every Windows drive: letter -> ssd/hdd/unknown."""
    now = time.time()
    hit = _KIND_CACHE.get("__win__")
    if hit and now - hit[0] < 300:
        return hit[1]
    from . import hardware as H
    script = (
        "$disks=@(Get-PhysicalDisk -ErrorAction SilentlyContinue); "
        "Get-Partition -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter -and [int][char]$_.DriveLetter -gt 0 } | "
        "ForEach-Object { $p=$_; $d=$disks | Where-Object { [string]$_.DeviceId -eq [string]$p.DiskNumber } | Select-Object -First 1; "
        "[PSCustomObject]@{Letter=[string]$p.DriveLetter; Media=[string]$d.MediaType; Bus=[string]$d.BusType} }"
    )
    out = {}
    for r in H._ps_json(script):
        media = str(r.get("Media") or "").strip().lower()
        bus = str(r.get("Bus") or "").strip().lower()
        kind = "ssd" if media in ("ssd", "4") or bus in ("nvme", "17") else "hdd" if media in ("hdd", "3") else "unknown"
        out[str(r.get("Letter") or "").upper()] = kind
    _KIND_CACHE["__win__"] = (now, out)
    return out


def _linux_labels():
    out = {}
    try:
        for p in Path("/dev/disk/by-label").iterdir():
            try:
                out[str(p.resolve())] = p.name.replace("\\x20", " ")
            except OSError:
                pass
    except OSError:
        pass
    return out


def _linux_removable(src):
    try:
        dev = os.path.realpath(src).split("/")[-1]
        p = Path("/sys/class/block") / dev
        if not p.exists():
            return False
        p = p.resolve()
        for c in (p, p.parent):
            f = c / "removable"
            if f.exists():
                return f.read_text().strip() == "1"
    except OSError:
        pass
    return False


def _make(path, label, kind, system, suggested=None, readonly=False):
    u = shutil.disk_usage(path)
    if suggested is None:
        suggested = os.path.join(path, "JivAI")
    probe = existing(suggested)
    writable = not readonly and os.access(probe, os.W_OK)
    return {"path": path, "label": label or ("Local Disk" if IS_WIN else Path(path).name or "System"),
            "kind": kind if kind in ("ssd", "hdd") else "unknown", "free_gb": round(u.free / GB, 2),
            "total_gb": round(u.total / GB, 2), "system": bool(system), "suggested_dir": suggested,
            "writable": bool(writable)}


def fixed_drives():
    """Every fixed local drive. Removable, optical and network drives are excluded."""
    out = []
    if IS_WIN:
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        k.GetDriveTypeW.restype = wintypes.UINT
        k.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                            ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
        mask = k.GetLogicalDrives()
        kinds = _windows_kinds()
        sysdrive = (os.environ.get("SystemDrive") or "C:").upper() + "\\"
        for i in range(26):
            if not mask & (1 << i):
                continue
            letter = chr(65 + i)
            p = letter + ":\\"
            if k.GetDriveTypeW(p) != 3:      # DRIVE_FIXED
                continue
            try:
                name, fs = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
                flags = wintypes.DWORD()
                k.GetVolumeInformationW(p, name, 261, None, None, ctypes.byref(flags), fs, 261)
                out.append(_make(p, name.value or "Local Disk", kinds.get(letter, "unknown"),
                                 p.upper() == sysdrive, readonly=bool(flags.value & 0x00080000)))
            except OSError:
                continue
        return out

    home = str(Path.home())
    if IS_MAC:
        candidates = [("/", "Macintosh HD", True)]
        try:
            for v in sorted(Path("/Volumes").iterdir()):
                if v.is_dir() and not v.is_symlink() and os.path.ismount(v):
                    info = ""
                    try:
                        info = subprocess.run(["diskutil", "info", str(v)], capture_output=True, text=True, timeout=5).stdout
                    except Exception:
                        pass
                    import re
                    if re.search(r"(Removable Media|Ejectable):\s*(Yes|Removable|Ejectable)", info):
                        # internal secondary disks are not ejectable; skip removable media
                        continue
                    if info and re.search(r"Internal:\s*No", info) and not re.search(r"Protocol:\s*(PCI-Express|Apple Fabric)", info):
                        continue
                    candidates.append((str(v), v.name, False))
        except OSError:
            pass
        seen = set()
        root_dev = os.stat("/").st_dev
        for p, label, system in candidates:
            try:
                dev = os.stat(p).st_dev
                if dev in seen or (not system and dev == root_dev):
                    continue
                seen.add(dev)
                suggested = os.path.join(home, "JivAI") if system else os.path.join(p, "JivAI")
                d = _make(p, label, _kind(p), system, suggested)
                if system:
                    # APFS: user data lives on a separate volume of the same container; the sealed root is read-only.
                    u = shutil.disk_usage(home)
                    d.update(free_gb=round(u.free / GB, 2), total_gb=round(u.total / GB, 2),
                             writable=os.access(existing(suggested), os.W_OK))
                out.append(d)
            except OSError:
                continue
        return out

    # Linux and other Unix systems
    labels = _linux_labels()
    groups = {}
    try:
        lines = Path("/proc/mounts").read_text().splitlines()
    except OSError:
        lines = []
    allowed_fs = {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "jfs", "reiserfs", "bcachefs", "ntfs", "ntfs3", "exfat", "vfat", "fuseblk", "overlay"}
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        src, mp, fs, opts = _unescape(parts[0]), _unescape(parts[1]), parts[2], parts[3].split(",")
        root = mp == "/"
        if not root:
            if fs not in allowed_fs or fs == "overlay":
                continue
            if not (src.startswith("/dev/") or fs in ("zfs", "btrfs")):
                continue
            if src.startswith(("/dev/loop", "/dev/sr", "/dev/ram")):
                continue
            if mp.startswith(("/boot", "/snap", "/proc", "/sys", "/dev", "/run/user", "/var/lib")):
                continue
            if _linux_removable(src):
                continue
        try:
            dev = os.stat(mp).st_dev
        except OSError:
            continue
        groups.setdefault(dev, []).append((mp, src, opts))

    if not groups or os.stat("/").st_dev not in groups:
        try:
            groups.setdefault(os.stat("/").st_dev, []).insert(0, ("/", "", ["rw"]))
        except OSError:
            pass

    home_dev = os.stat(home).st_dev if os.path.exists(home) else None
    root_dev = os.stat("/").st_dev
    for dev, mounts in groups.items():
        system = dev == root_dev
        rw = [m for m in mounts if "ro" not in m[2]]
        if not rw:
            continue
        primary = next((m for m in rw if m[0] == "/"), rw[0])
        mp, src, opts = primary
        suggested = None
        if dev == home_dev:
            suggested = os.path.join(home, "JivAI")
        else:
            for m, _, _ in rw:
                if os.access(m, os.W_OK):
                    suggested = os.path.join(m, "JivAI")
                    break
        if suggested is None:
            suggested = os.path.join(mp, "JivAI")
        try:
            label = labels.get(os.path.realpath(src)) if src else ""
            d = _make(mp, label or ("System" if system else (Path(mp).name or os.path.basename(src))),
                      _kind(mp), system, suggested)
            d["mounts"] = [m[0] for m in mounts]
            d["device"] = dev
            out.append(d)
        except OSError:
            continue
    out.sort(key=lambda d: (not d["system"], d["path"]))
    return out


def required_gb(size_gb, extra_gb=0.0):
    """Disk space needed: install size + 10% for temporary files + 0.5 GB buffer."""
    size = max(0.0, float(size_gb or 0)) + max(0.0, float(extra_gb or 0))
    return round(size * 1.1 + 0.5, 2)


def evaluate(drives, size_gb, remembered=None, extra_gb=0.0):
    """Annotate drives, choose the SSD with most free space that fits, and apply the remembered choice."""
    need = required_gb(size_gb, extra_gb)
    rows = []
    for src in drives:
        d = dict(src)
        free = float(d.get("free_gb") or 0)
        total = float(d.get("total_gb") or 0)
        d["recommended"] = False
        d["disabled"] = False
        d["reason"] = ""
        d["warning"] = ""
        if free < need:
            d["disabled"] = True
            d["reason"] = f"Not enough space: needs {need:g} GB including buffer."
        elif d.get("writable") is False:
            d["unwritable"] = f"Jiv can't write to {d.get('suggested_dir')}. Browse to choose another folder on this drive."
        if d.get("system"):
            limit = max(10.0, min(total * 0.1, 30.0))
            after = free - float(size_gb or 0) - float(extra_gb or 0)
            if free < limit or after < limit:
                d["warning"] = (f"System drive is low on space: {free:.1f} GB free now, about {max(0, after):.1f} GB after this install. "
                                "Use another drive if you can.")
        rows.append(d)

    usable = [d for d in rows if not d["disabled"]]
    ssds = [d for d in usable if d.get("kind") == "ssd"]
    writable = [d for d in usable if not d.get("unwritable")]
    pool = [d for d in ssds if not d.get("unwritable")]
    rec = max(pool, key=lambda d: float(d.get("free_gb") or 0), default=None)
    if rec is None and writable:
        rec = max(writable, key=lambda d: float(d.get("free_gb") or 0))
    if rec:
        rec["recommended"] = True

    selected = rec["path"] if rec else ""
    folder = rec["suggested_dir"] if rec else ""
    is_remembered = False
    memory_warning = ""
    if remembered and isinstance(remembered, dict) and remembered.get("drive"):
        m = next((d for d in rows if same(d["path"], remembered["drive"])), None)
        if m and not m["disabled"]:
            selected, folder, is_remembered = m["path"], remembered.get("folder") or m["suggested_dir"], True
        elif m:
            memory_warning = f"Your remembered drive {m['path']} can't be used: {m['reason']}"
        else:
            memory_warning = f"Your remembered drive {remembered['drive']} is not connected."
    return {"drives": rows, "required_gb": need, "recommended": rec["path"] if rec else "",
            "selected": selected, "folder": folder, "remembered": is_remembered, "memory_warning": memory_warning}


def drive_for(path, drives):
    """Return the fixed drive containing path, following symlinks."""
    p = Path(path).expanduser()
    resolved = str(p.resolve(strict=False))
    if IS_WIN:
        hits = [d for d in drives if within(resolved, d["path"])]
        return max(hits, key=lambda d: len(d["path"]), default=None)
    if IS_MAC:
        hits = [d for d in drives if within(resolved, d["path"])]
        return max(hits, key=lambda d: len(d["path"]), default=None)
    try:
        dev = os.stat(existing(resolved)).st_dev
    except OSError:
        return None
    for d in drives:
        if d.get("device") is not None:
            if d["device"] == dev:
                return d
        else:
            try:
                if os.stat(d["path"]).st_dev == dev:
                    return d
            except OSError:
                pass
    return None


def validate(drive, folder, size_gb, extra_gb=0.0, drives=None):
    if not drive or not folder:
        raise DriveError("Choose a drive and an install folder first.")
    drives = fixed_drives() if drives is None else drives
    d = next((x for x in drives if same(x["path"], drive)), None)
    if not d:
        raise DriveError("The chosen drive is not available.")
    folder = str(folder).strip()
    if "\x00" in folder or any(ord(c) < 32 for c in folder):
        raise DriveError("The install folder contains invalid characters.")
    p = Path(folder).expanduser()
    if not p.is_absolute():
        raise DriveError("Enter an absolute folder path.")
    if ".." in p.parts:
        raise DriveError("The install folder must not contain '..'.")
    actual = drive_for(p, drives)
    if not actual or not same(actual["path"], d["path"]):
        raise DriveError(f"{p} is not on the chosen drive {d['path']}.")
    need = required_gb(size_gb, extra_gb)
    if float(d.get("free_gb") or 0) < need:
        raise DriveError(f"Not enough free space on {d['path']}: needs {need:g} GB including buffer, {d.get('free_gb', 0):g} GB free.")
    probe = existing(p)
    if p.exists() and not p.is_dir():
        raise DriveError(f"{p} is a file, not a folder.")
    if not os.access(probe, os.W_OK):
        raise DriveError(f"Jiv can't write to {probe}. Choose another folder.")
    return d, str(p)


def browse(drive, folder, drives=None):
    """List subfolders of a folder on one fixed drive for the in-app folder picker."""
    drives = fixed_drives() if drives is None else drives
    d = next((x for x in drives if same(x["path"], drive)), None)
    if not d:
        raise DriveError("The chosen drive is not available.")
    p = Path(folder or d["path"]).expanduser()
    if not p.is_absolute():
        raise DriveError("Enter an absolute folder path.")
    p = existing(p)
    actual = drive_for(p, drives)
    if not actual or not same(actual["path"], d["path"]):
        p = Path(d["path"])
    folders = []
    error = ""
    try:
        for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            try:
                if c.is_dir() and not c.name.startswith(".") and not c.is_symlink():
                    a = drive_for(c, drives)
                    if a and same(a["path"], d["path"]):
                        folders.append({"name": c.name, "path": str(c)})
            except OSError:
                continue
            if len(folders) >= 300:
                break
    except OSError as e:
        error = f"Can't read this folder: {e.strerror or e}"
    parent = None
    if p.parent != p:
        a = drive_for(p.parent, drives)
        if a and same(a["path"], d["path"]):
            parent = str(p.parent)
    return {"ok": True, "path": str(p), "parent": parent, "folders": folders,
            "writable": os.access(p, os.W_OK), "error": error, "sep": os.sep}


def signature(endpoint, req):
    """Bind a drive choice to the install request it was made for."""
    req = req or {}
    if endpoint == "/api/setup/center/install":
        items = [str(x) for x in (req.get("items") or [])]
        val = {"items": sorted(items), "recommended": bool(req.get("recommended")) and not items}
    elif endpoint in ("/api/setup/finder/install", "/api/setup/finder/preview"):
        val = sorted(str(x) for x in (req.get("ids") or []))
        endpoint = "/api/setup/finder/install"
    elif endpoint == "/api/ollama/pull":
        val = str(req.get("model") or "").strip()
    elif endpoint == "/api/ollama/install":
        val = req.get("method", "installer")
    elif endpoint == "/api/setup/center/faceswap":
        val = [bool(req.get("enhancer")), bool(req.get("only_enhancer"))]
    elif endpoint == "/api/languages/install":
        val = req.get("id")
    else:
        val = None
    return hashlib.sha256(json.dumps([endpoint, val], sort_keys=True).encode()).hexdigest()


def clean_endpoint(endpoint):
    return "/api/setup/finder/install" if endpoint == "/api/setup/finder/preview" else endpoint


def create_session(endpoint, req, info):
    endpoint = clean_endpoint(endpoint)
    with LOCK:
        now = time.time()
        for k in [k for k, v in TOKENS.items() if v["expires"] < now]:
            TOKENS.pop(k, None)
        t = secrets.token_urlsafe(24)
        TOKENS[t] = {"endpoint": endpoint, "request": dict(req or {}), "info": dict(info), "state": "open",
                     "expires": now + 1800}
        return t


def get_token(token, endpoint=None, req=None):
    with LOCK:
        if not token or not isinstance(token, str) or token not in TOKENS:
            raise DriveError("Choose which drive to install to before installing. Nothing was downloaded.")
        t = TOKENS[token]
        if t["expires"] < time.time():
            TOKENS.pop(token, None)
            raise DriveError("The drive choice expired. Choose a drive again.")
        if endpoint is not None:
            endpoint = clean_endpoint(endpoint)
            if t["endpoint"] != endpoint:
                raise DriveError("This drive choice belongs to a different install.")
            if req is not None and signature(endpoint, req) != signature(endpoint, t["request"]):
                raise DriveError("The items to install changed after the drive was chosen. Choose a drive again.")
        return t


def consume(token, endpoint, req):
    with LOCK:
        t = get_token(token, endpoint, req)
        if t["state"] != "confirmed":
            raise DriveError("Confirm the drive and the total download size before installing. Nothing was downloaded.")
        TOKENS.pop(token, None)
        return t


def other_media_dirs(install_dir):
    """Other folders Jiv previously installed media into. Enabled only for folders recorded by drive selection."""
    from . import ollama_location as OL
    c = OL.CFG["c"]
    if c is None or not install_dir:
        return []
    previous = list(c.get("media_install_dirs") or [])
    if not previous:
        return []
    current = c.get("media_install_dir") or ""
    known = ([current] if current else []) + previous
    if not any(same(install_dir, k) for k in known):
        return []
    out = []
    for k in known:
        if k and not same(k, install_dir) and not any(same(k, x) for x in out):
            out.append(k)
    return out
