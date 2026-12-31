"""Jiv 1.15.1: where Ollama stores models (OLLAMA_MODELS).

Ollama reads OLLAMA_MODELS when its server starts. Jiv only starts, stops and restarts an
`ollama serve` process that it started itself. A server the user started is never stopped.
"""
import asyncio, hashlib, json, os, shlex, shutil, subprocess, sys, time
from pathlib import Path
from urllib.parse import urlparse

from .config import data_dir
from .drives import DriveError, existing, same, within

CFG = {"c": None}
MANAGED: dict = {}
LOCK = None


def bind(cfg):
    CFG["c"] = cfg


def config():
    if CFG["c"] is not None:
        return CFG["c"]
    from .config import Config
    CFG["c"] = Config()
    return CFG["c"]


def configured():
    c = CFG["c"]
    return str(c.get("ollama_models_dir") or "") if c is not None else ""


def target(folder):
    return str(Path(folder) / "ollama" / "models")


def local(url):
    try:
        h = (urlparse(url if "://" in url else "http://" + url).hostname or "").lower()
        return h in ("localhost", "127.0.0.1", "::1", "0.0.0.0")
    except Exception:
        return False


def identity(pid):
    """Stable process start identity, to avoid acting on a reused PID."""
    try:
        pid = int(pid)
        if pid <= 0:
            return ""
        if sys.platform.startswith("linux"):
            s = Path(f"/proc/{pid}/stat").read_text()
            rest = s[s.rfind(")") + 2:].split()
            if rest[0] == "Z":
                return ""
            return rest[19]
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = wintypes.HANDLE
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return ""
            try:
                code = wintypes.DWORD()
                k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
                if k.GetExitCodeProcess(h, ctypes.byref(code)) and code.value != 259:
                    return ""
                ct, et, kt, ut = (wintypes.FILETIME() for _ in range(4))
                k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
                if not k.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    return ""
                return str((ct.dwHighDateTime << 32) | ct.dwLowDateTime)
            finally:
                k.CloseHandle(h)
        out = subprocess.run(["ps", "-o", "lstart=", "-o", "stat=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=5).stdout.strip()
        if not out or out.split()[-1].startswith("Z"):
            return ""
        return out.rsplit(None, 1)[0]
    except Exception:
        return ""


def _record_file():
    return data_dir() / "ollama-managed.json"


def record(proc, url, models):
    """Remember an Ollama server that Jiv started."""
    pid = getattr(proc, "pid", None)
    ident = identity(pid) if isinstance(pid, int) else ""
    MANAGED.clear()
    MANAGED.update(proc=proc, pid=pid, identity=ident, url=url.rstrip("/"), models=str(models))
    if ident:
        try:
            _record_file().write_text(json.dumps({k: v for k, v in MANAGED.items() if k != "proc"}), "utf-8")
        except OSError:
            pass


def managed():
    """The live Ollama server started by Jiv, including one left running by a previous Jiv session."""
    if not MANAGED:
        try:
            d = json.loads(_record_file().read_text("utf-8"))
            if isinstance(d, dict) and d.get("pid") and d.get("identity"):
                MANAGED.update(d)
        except Exception:
            pass
    if not MANAGED:
        return None
    pid, ident = MANAGED.get("pid"), MANAGED.get("identity")
    if not ident or identity(pid) != ident:
        return None
    return MANAGED


def _equiv(a, b):
    def n(u):
        p = urlparse(u if "://" in u else "http://" + u)
        return p.port or (443 if p.scheme == "https" else 80)
    try:
        return local(a) and local(b) and n(a) == n(b)
    except ValueError:
        return False


def _linux_server(url):
    """(pid, env dict or None) of the Linux process listening on the Ollama port, if readable."""
    if not sys.platform.startswith("linux"):
        return None, None
    try:
        p = urlparse(url if "://" in url else "http://" + url)
        port = p.port or 11434
        inodes = set()
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for line in Path(f).read_text().splitlines()[1:]:
                    cols = line.split()
                    if len(cols) > 9 and cols[3] == "0A" and int(cols[1].rsplit(":", 1)[1], 16) == port:
                        inodes.add(f"socket:[{cols[9]}]")
            except OSError:
                pass
        if not inodes:
            return None, None
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                for fd in (proc / "fd").iterdir():
                    try:
                        link = os.readlink(fd)
                    except OSError:
                        continue
                    if link in inodes:
                        env = {}
                        for item in (proc / "environ").read_bytes().split(b"\0"):
                            if b"=" in item:
                                k, v = item.split(b"=", 1)
                                if k in (b"OLLAMA_MODELS", b"HOME"):
                                    env[k.decode()] = v.decode(errors="replace")
                        return int(proc.name), env
            except OSError:
                continue
    except Exception:
        pass
    return None, None


def _default_dir(running=False):
    env = os.environ.get("OLLAMA_MODELS")
    if sys.platform.startswith("linux") and running:
        try:
            if Path("/usr/share/ollama/.ollama").exists() and not env:
                service = Path("/etc/systemd/system/ollama.service")
                if service.exists():
                    drop = Path("/etc/systemd/system/ollama.service.d")
                    texts = [service.read_text(errors="replace")]
                    if drop.exists():
                        texts += [p.read_text(errors="replace") for p in sorted(drop.glob("*.conf"))]
                    import re
                    for t in texts:
                        for m in re.finditer(r"OLLAMA_MODELS=([^\"'\n]+)", t):
                            return m.group(1).strip()
                    return "/usr/share/ollama/.ollama/models"
        except OSError:
            pass
    if not env and sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                v, _ = winreg.QueryValueEx(k, "OLLAMA_MODELS")
                if v:
                    env = os.path.expandvars(v)
        except OSError:
            pass
    return str(Path(env).expanduser()) if env else str(Path.home() / ".ollama" / "models")


def files(root):
    """Model data only: blobs and manifests. Refuse symlinks so a move can't touch other files."""
    root = Path(root)
    out = []
    for sub in ("blobs", "manifests", "manifests-v2"):
        base = root / sub
        if not base.exists():
            continue
        if base.is_symlink():
            raise DriveError(f"{base} is a symbolic link. Move these models manually.")
        for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                if p.is_symlink():
                    raise DriveError(f"{p} is a symbolic link. Move these models manually.")
            for name in filenames:
                out.append(Path(dirpath) / name)
    # blobs first, manifests last
    out.sort(key=lambda p: (0 if p.relative_to(root).parts[0] == "blobs" else 1, str(p)))
    return out


def inventory(root):
    try:
        fs = files(root)
        size = sum(p.stat().st_size for p in fs)
        count = sum(1 for p in fs if p.relative_to(root).parts[0] in ("manifests", "manifests-v2"))
        return {"bytes": size, "gb": round(size / 1024 ** 3, 2), "models": count, "files": len(fs)}
    except (OSError, DriveError) as e:
        return {"bytes": 0, "gb": 0, "models": 0, "files": 0, "error": str(e)}


async def status(url):
    from . import ollama_mgr as OM
    running = bool(await OM.version(url))
    m = await asyncio.to_thread(managed) if local(url) else None
    if m and not _equiv(m.get("url", ""), url):
        m = None
    verified = False
    if not local(url):
        mode = "remote"
        current = ""
    elif m and running:
        mode = "managed"
        current = m.get("models") or ""
        verified = True
    elif running:
        mode = "user"
        _, env = await asyncio.to_thread(_linux_server, url)
        if env is not None:
            current = env.get("OLLAMA_MODELS") or str(Path(env.get("HOME") or Path.home()) / ".ollama" / "models")
            verified = True
        else:
            current = _default_dir(running=True)
    else:
        mode = "stopped"
        current = configured() or _default_dir(running=False)
    inv = await asyncio.to_thread(inventory, current) if current else {"bytes": 0, "gb": 0, "models": 0, "files": 0}
    return {"mode": mode, "running": running, "current": current, "verified": verified,
            "configured": configured(), "existing": inv, "platform": sys.platform, "url": url}


def instructions(dest):
    if sys.platform == "win32":
        q = str(dest).replace("'", "''")
        return [f"[Environment]::SetEnvironmentVariable('OLLAMA_MODELS', '{q}', 'User')",
                "Quit Ollama from the taskbar tray, then start Ollama again from the Start menu."]
    if sys.platform == "darwin":
        return [f"launchctl setenv OLLAMA_MODELS {shlex.quote(str(dest))}",
                "Quit Ollama, then open Ollama again. (For Homebrew: add OLLAMA_MODELS to its service configuration.)"]
    d = str(dest).replace("\\", "\\\\").replace('"', '\\"')
    return ["sudo systemctl edit ollama.service",
            f'[Service]\nEnvironment="OLLAMA_MODELS={d}"',
            f"sudo install -d -o ollama -g ollama {shlex.quote(str(dest))}",
            "sudo systemctl daemon-reload && sudo systemctl restart ollama",
            f"If you start Ollama yourself: OLLAMA_MODELS={shlex.quote(str(dest))} ollama serve"]


def _hash(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def check_move(src, dest):
    if not src:
        raise DriveError("The current Ollama model folder is unknown, so its models can't be moved.")
    s, d = Path(src).resolve(), Path(dest).resolve()
    if s == d:
        raise DriveError("The existing models are already in this folder.")
    if within(d, s) or within(s, d):
        raise DriveError("The old and new Ollama folders are inside each other. Choose a separate folder.")
    fs = files(s)
    extra = 0
    for p in fs:
        q = d / p.relative_to(s)
        for parent in [q, *q.parents]:
            if parent == d.parent:
                break
            if parent.is_symlink():
                raise DriveError(f"{parent} is a symbolic link. Choose another destination.")
        if q.exists():
            if not q.is_file() or q.stat().st_size != p.stat().st_size or _hash(q) != _hash(p):
                raise DriveError(f"The destination already contains a different file: {q}. Nothing was moved.")
        else:
            extra += p.stat().st_size
    if shutil.disk_usage(existing(d)).free < extra + 512 * 1024 ** 2:
        raise DriveError("Not enough free space to move the existing Ollama models.")
    return fs


def copy_models(src, dest):
    """Copy and verify. Returns (all copied/reused source files, newly created destination files)."""
    s, d = Path(src).resolve(), Path(dest).resolve()
    fs = check_move(s, d)
    created = []
    try:
        for p in fs:
            q = d / p.relative_to(s)
            if q.exists():
                continue
            q.parent.mkdir(parents=True, exist_ok=True)
            created.append(q)
            shutil.copy2(p, q)
            if _hash(p) != _hash(q):
                raise DriveError(f"Verification failed while copying {p}.")
    except Exception:
        for q in created:
            try:
                q.unlink()
            except OSError:
                pass
        raise
    return fs, created


def remove_originals(src, dest, fs):
    """Delete only originals whose destination copy still exists with the same size."""
    s, d = Path(src).resolve(), Path(dest).resolve()
    left = []
    # manifests first so a partial cleanup never leaves manifests pointing at deleted blobs
    for p in reversed(fs):
        q = d / p.relative_to(s)
        try:
            if q.is_file() and p.is_file() and q.stat().st_size == p.stat().st_size:
                p.unlink()
            else:
                left.append(str(p))
        except OSError:
            left.append(str(p))
    for sub in ("blobs", "manifests", "manifests-v2"):
        base = s / sub
        if base.is_dir() and not base.is_symlink():
            for dirpath, _, _ in os.walk(base, topdown=False):
                try:
                    Path(dirpath).rmdir()
                except OSError:
                    pass
    return left


def stop_managed():
    m = managed()
    if not m:
        return
    pid = int(m["pid"])
    proc = m.get("proc")
    if sys.platform == "win32":
        # include Ollama runner child processes
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                       creationflags=0x08000000, timeout=15)
    else:
        import signal
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
            else:
                os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    for _ in range(40):
        if proc is not None:
            try:
                proc.poll()
            except Exception:
                pass
        if identity(pid) != m.get("identity"):
            break
        time.sleep(0.25)
    else:
        try:
            if sys.platform != "win32":
                import signal
                os.kill(pid, signal.SIGKILL)
                time.sleep(0.5)
        except ProcessLookupError:
            pass
    if identity(pid) == m.get("identity"):
        raise DriveError("Jiv could not stop its Ollama server. Nothing was downloaded.")
    MANAGED.clear()
    try:
        _record_file().unlink()
    except OSError:
        pass


def _lock():
    global LOCK
    # asyncio locks bind to an event loop; use one per loop (tests start several loops)
    loop = asyncio.get_running_loop()
    if not isinstance(LOCK, tuple) or LOCK[0] is not loop:
        LOCK = (loop, asyncio.Lock())
    return LOCK[1]


async def preflight(url, dest, *, installing=False, manual_confirmed=False):
    """Check, without changing anything, that Ollama can use dest."""
    if not local(url):
        raise DriveError(f"Ollama at {url} is on another computer. Jiv can't change that computer's model folder.")
    st = await status(url)
    if st["mode"] == "user":
        matches = bool(st["current"]) and same(st["current"], dest)
        if matches:
            return st
        if manual_confirmed and not st["verified"]:
            return st
        raise DriveError(
            f"Ollama is running, but Jiv did not start it, so Jiv won't restart it. Its model folder appears to be {st['current']}. "
            f"Set OLLAMA_MODELS to {dest} and restart Ollama yourself, or stop Ollama so Jiv can start it. Nothing was downloaded.")
    from . import ollama_mgr as OM
    if st["mode"] == "stopped" and not installing and not OM.find_binary():
        raise DriveError("Ollama is not installed. Install Ollama first, then download the model.")
    return st


async def apply(url, dest, *, move=False, move_confirmed=False, manual_confirmed=False, busy=False,
                defer_start=False):
    """Apply the chosen model folder. Existing models stay where they are unless a move was explicitly confirmed."""
    from . import ollama_mgr as OM
    if move and not move_confirmed:
        raise DriveError("Moving existing Ollama models needs your confirmation.")
    async with _lock():
        st = await preflight(url, dest, installing=defer_start, manual_confirmed=manual_confirmed)
        c = config()
        current = st["current"]
        unchanged = bool(current) and same(current, dest)
        if st["mode"] == "user":
            if move:
                raise DriveError("Jiv can't move models while a user-managed Ollama server is running.")
            return st
        if st["mode"] == "managed" and unchanged:
            return st
        if busy:
            raise DriveError("Another Ollama download or install is running. Wait for it to finish before changing the model folder.")
        Path(dest).mkdir(parents=True, exist_ok=True)
        if move:
            await asyncio.to_thread(check_move, current, dest)

        previous = configured()
        was_running = st["mode"] == "managed"
        if was_running:
            await asyncio.to_thread(stop_managed)

        copied, created = [], []
        try:
            if move:
                copied, created = await asyncio.to_thread(copy_models, current, dest)
            c.update({"ollama_models_dir": str(dest)})
            if not defer_start:
                ok, msg = await OM.ensure_running(url)
                if not ok:
                    raise DriveError(f"Ollama did not start with the new model folder: {msg}")
                # ensure_running reuses any server that appeared in the meantime
                after = await status(url)
                if after["mode"] != "managed" or not same(after["current"], dest):
                    raise DriveError("Another Ollama server started, and it is not using the chosen model folder.")
        except Exception:
            try:
                if managed():
                    await asyncio.to_thread(stop_managed)
            except Exception:
                pass
            for q in created:
                try:
                    q.unlink()
                except OSError:
                    pass
            c.update({"ollama_models_dir": previous})
            if was_running:
                try:
                    await OM.ensure_running(url)
                except Exception:
                    pass
            raise
        left = []
        if move:
            if defer_start:
                # Keep originals until a server has actually used the destination.
                # The caller installs Ollama first; use finalize below is not needed because installs don't move.
                pass
            else:
                left = await asyncio.to_thread(remove_originals, current, dest, copied)
        return {**st, "current": str(dest), "moved": bool(move and not defer_start), "left": left}
