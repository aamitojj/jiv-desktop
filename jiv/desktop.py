"""Jiv 1.16.0 native desktop window.

Uses pywebview: Edge WebView2 on Windows, WKWebView on macOS, GTK or Qt on Linux.
If the native window cannot start, the caller falls back to the browser.
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .config import data_dir

APP_ID = "Jiv.Desktop"
TITLE = "Jiv"
MIN_SIZE = (820, 560)
DEFAULT_SIZE = (1280, 820)
WEBVIEW2_CLIENT = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_BOOTSTRAP = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"


LOG_MAX_BYTES = 1_000_000

# Why the native window was not used, for the in-app banner (1.18.1).
STATUS = {
    "mode": "starting",        # starting | window | browser | fallback | none
    "fallback": False,         # True only when the app window was tried and failed
    "reason": "",
    "detail": "",
    "webview2_missing": False,
    "setting": "window",
}
RETRY = {"requested": False}
_SERVER = {"server": None}


def log_path():
    return data_dir() / "logs" / "desktop.log"


def log(msg, exc=None):
    """Print, and also append to <data dir>/logs/desktop.log (pythonw has no console, so this is the persistent record)."""
    line = f"[desktop] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        import traceback
        p = log_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            if p.exists() and p.stat().st_size > LOG_MAX_BYTES:
                os.replace(p, p.with_name("desktop.log.1"))
        except OSError:
            pass
        text = time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n"
        if exc is not None:
            text += "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with open(p, "a", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass


def set_status(**kw):
    STATUS.update(kw)
    try:
        (data_dir() / "desktop-status.json").write_text(json.dumps(STATUS), "utf-8")
    except Exception:
        pass


def public_status():
    d = dict(STATUS)
    d["log"] = str(log_path())
    d["platform"] = sys.platform
    return d


def bind_server(server):
    _SERVER["server"] = server


def request_retry_window():
    """Ask the launcher loop to stop serving in the browser and start Jiv again in app-window mode."""
    RETRY["requested"] = True
    srv = _SERVER["server"]
    if srv is not None:
        srv.should_exit = True
    log("retry in app window requested")


def unblock_windows_files():
    """Remove the Mark-of-the-Web (Zone.Identifier) from bundled .NET/WebView2 DLLs.
    Files extracted from a downloaded zip keep the mark, and .NET refuses to load a marked
    Python.Runtime.dll ('Failed to resolve Python.Runtime.Loader.Initialize'), which drops Jiv into the browser."""
    if sys.platform != "win32":
        return 0
    here = Path(__file__).resolve().parent.parent
    roots = [here / "vendor" / "win32", here / "webview"]
    site_roots = []
    for entry in list(sys.path):
        if entry and str(entry).lower().replace("/", "\\").endswith("site-packages"):
            site_roots.append(Path(entry))
    n = 0
    seen = set()
    files = []
    for root in roots + [r / "pythonnet" for r in site_roots] + [r / "clr_loader" for r in site_roots] + [r / "webview" for r in site_roots]:
        try:
            if not root.exists():
                continue
        except OSError:
            continue
        for dp, _dns, fns in os.walk(root):
            for fn in fns:
                if fn.lower().endswith((".dll", ".pyd", ".exe")):
                    files.append(Path(dp) / fn)
    for r in site_roots:
        files += list(r.glob("_cffi_backend*.pyd"))
    for f in files:
        key = str(f).lower()
        if key in seen:
            continue
        seen.add(key)
        try:
            os.remove(str(f) + ":Zone.Identifier")
            n += 1
        except OSError:
            pass
    if n:
        log(f"unblocked {n} downloaded DLL/PYD file(s) (Mark of the Web removed)")
    return n


def prepare_pythonnet():
    """Help pythonnet find the Python DLL (embedded Python) ."""
    if sys.platform != "win32":
        return
    try:
        dll = Path(sys.base_prefix) / f"python{sys.version_info[0]}{sys.version_info[1]}.dll"
        if dll.exists() and not os.environ.get("PYTHONNET_PYDLL"):
            os.environ["PYTHONNET_PYDLL"] = str(dll)
    except Exception:
        pass


def choose_ui(args_no_browser=False, args_browser=False, setting="window", webview_available=None):
    """Return 'none', 'browser' or 'window'."""
    if args_no_browser:
        return "none"
    if args_browser or setting == "browser":
        return "browser"
    if webview_available is False:
        return "browser"
    return "window"


def instance_path():
    return data_dir() / "instance.json"


def geometry_path():
    return data_dir() / "window.json"


def load_geometry():
    try:
        d = json.loads(geometry_path().read_text("utf-8"))
    except Exception:
        return {"width": DEFAULT_SIZE[0], "height": DEFAULT_SIZE[1], "x": None, "y": None}
    w = max(MIN_SIZE[0], int(d.get("width") or DEFAULT_SIZE[0]))
    h = max(MIN_SIZE[1], int(d.get("height") or DEFAULT_SIZE[1]))
    x, y = d.get("x"), d.get("y")
    return {"width": w, "height": h, "x": x if isinstance(x, int) else None, "y": y if isinstance(y, int) else None}


def save_geometry(width, height, x=None, y=None):
    data = {"width": max(MIN_SIZE[0], int(width)), "height": max(MIN_SIZE[1], int(height))}
    if isinstance(x, int):
        data["x"] = x
    if isinstance(y, int):
        data["y"] = y
    geometry_path().write_text(json.dumps(data), "utf-8")


class InstanceLock:
    """Exclusive lock so a second launch can focus the existing window."""

    def __init__(self):
        self.fh = None
        self.path = data_dir() / "instance.lock"

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.fh.close()
            self.fh = None
            return False

    def release(self):
        if not self.fh:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.fh.close()
        self.fh = None


def write_instance(info):
    instance_path().write_text(json.dumps(info), "utf-8")


def read_instance():
    try:
        return json.loads(instance_path().read_text("utf-8"))
    except Exception:
        return {}


def clear_instance():
    try:
        instance_path().unlink()
    except OSError:
        pass


def focus_existing(timeout=2.0):
    info = read_instance()
    port, token = info.get("control_port"), info.get("token")
    if not port or not token:
        return False
    try:
        import urllib.request
        req = urllib.request.Request(
            f"http://127.0.0.1:{int(port)}/focus",
            data=b"{}",
            headers={"X-Jiv-Instance": str(token), "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception as e:
        log(f"could not focus the existing window: {e}")
        return False


class ControlServer:
    def __init__(self, on_focus):
        self.on_focus = on_focus
        self.token = os.urandom(16).hex()
        self.httpd = None
        self.port = None

    def start(self):
        owner = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                if self.path != "/focus" or self.headers.get("X-Jiv-Instance") != owner.token:
                    self.send_response(403)
                    self.end_headers()
                    return
                try:
                    owner.on_focus()
                except Exception as e:
                    log(f"focus failed: {e}")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"ok":true}')

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self.port

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()


def webview2_installed():
    if sys.platform != "win32":
        return True
    try:
        import winreg
    except ImportError:
        return False
    paths = [
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{WEBVIEW2_CLIENT}"),
    ]
    for root, path in paths:
        try:
            with winreg.OpenKey(root, path) as k:
                pv, _ = winreg.QueryValueEx(k, "pv")
                if pv and pv != "0.0.0.0":
                    return True
        except OSError:
            continue
    return False


def install_webview2():
    """Download and silently run the Evergreen bootstrapper. Returns True if runtime is present afterwards."""
    if webview2_installed():
        return True
    import tempfile
    import urllib.request
    dest = Path(tempfile.gettempdir()) / "MicrosoftEdgeWebview2Setup.exe"
    try:
        log("WebView2 runtime is missing; downloading the bootstrapper")
        urllib.request.urlretrieve(WEBVIEW2_BOOTSTRAP, dest)
        import subprocess
        subprocess.run([str(dest), "/silent", "/install"], check=False, timeout=300)
    except Exception as e:
        log(f"WebView2 bootstrapper failed: {e}")
        return False
    return webview2_installed()


def set_app_id():
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception as e:
        log(f"AppUserModelID not set: {e}")


def icon_path():
    here = Path(__file__).resolve().parent.parent
    for p in (here / "installer" / "jiv.ico", here / "jiv" / "static" / "icon.png", here / "app" / "installer" / "jiv.ico"):
        if p.exists():
            return str(p)
    # installed layout: {app}\app\...
    p = Path(__file__).resolve().parent / "static" / "icon.png"
    return str(p) if p.exists() else None


def external_url(url, local_origin):
    try:
        u = urlparse(url)
    except Exception:
        return False
    if u.scheme not in ("http", "https"):
        return u.scheme in ("mailto",)
    origin = f"{u.scheme}://{u.netloc}".rstrip("/")
    return origin != local_origin.rstrip("/")


def open_external(url):
    webbrowser.open(url)


def _force_dark_titlebar(window):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        native = getattr(window, "native", None)
        handle = None
        if native is not None and hasattr(native, "Handle"):
            handle = int(native.Handle.ToInt64())
        if not handle:
            return
        dwm = ctypes.windll.dwmapi
        try:
            from . import config as _C
            th = (_C.Config().get("theme", "ivory") or "ivory").lower()
            if th in ("ivory", "light"):
                value = ctypes.c_int(0)          # light title bar on Windows 10/11
                dwm.DwmSetWindowAttribute(handle, 20, ctypes.byref(value), ctypes.sizeof(value))
                cap = ctypes.c_int(0x00F6F9FA if th == "ivory" else 0x00E5E6E9)   # warm off-white #FAF9F6
                txt = ctypes.c_int(0x001F1F1F)   # dark-grey text #1F1F1F
                brd = ctypes.c_int(0x00DCE4E7)   # soft hairline #E7E4DC
                dwm.DwmSetWindowAttribute(handle, 35, ctypes.byref(cap), ctypes.sizeof(cap))
                dwm.DwmSetWindowAttribute(handle, 36, ctypes.byref(txt), ctypes.sizeof(txt))
                dwm.DwmSetWindowAttribute(handle, 34, ctypes.byref(brd), ctypes.sizeof(brd))
            else:
                value = ctypes.c_int(1)          # dark title bar
                dwm.DwmSetWindowAttribute(handle, 20, ctypes.byref(value), ctypes.sizeof(value))
                if th == "jarvis":
                    cap = ctypes.c_int(0x001B0D06)   # deep navy #060d1b (COLORREF 0x00BBGGRR)
                    brd = ctypes.c_int(0x00FFD800)   # cyan #00d8ff
                else:
                    cap = ctypes.c_int(0x000A0A0A)   # dark #0a0a0a
                    brd = ctypes.c_int(0x001A1AFF)   # red #ff1a1a
                dwm.DwmSetWindowAttribute(handle, 35, ctypes.byref(cap), ctypes.sizeof(cap))
                dwm.DwmSetWindowAttribute(handle, 34, ctypes.byref(brd), ctypes.sizeof(brd))
        except Exception:
            pass
    except Exception as e:
        log(f"dark title bar unavailable: {e}")


def _grant_local_media(window, local_origin):
    """Allow camera/microphone only for Jiv's own local origin."""
    if sys.platform != "win32":
        return
    try:
        native = window.native
        core = native.webview.CoreWebView2

        def on_permission(sender, args):
            uri = str(args.Uri)
            kind = str(args.PermissionKind)
            is_local = not external_url(uri, local_origin)
            is_media = ("Camera" in kind or "Microphone" in kind or kind in ("1", "2"))
            if is_local and is_media:
                args.State = 1  # CoreWebView2PermissionState.Allow
            elif not is_local:
                args.State = 2  # Deny

        core.PermissionRequested += on_permission
    except Exception as e:
        log(f"camera permission hook unavailable: {e}")


def _guard_navigation(window, local_origin):
    if sys.platform != "win32":
        return
    try:
        native = window.native
        core = native.webview.CoreWebView2

        def on_nav(sender, args):
            uri = str(args.Uri)
            if external_url(uri, local_origin):
                args.Cancel = True
                open_external(uri)

        core.NavigationStarting += on_nav
    except Exception as e:
        log(f"navigation guard unavailable: {e}")


def _tb(e):
    import traceback
    return "".join(traceback.format_exception(type(e), e, e.__traceback__))[-4000:]


def run_window(url, server, setup_hash=""):
    """Open the native window. Returns True if the window ran, False if the caller should fall back."""
    if sys.platform == "win32":
        try:
            unblock_windows_files()
        except Exception as e:
            log(f"could not unblock bundled DLLs: {e}", e)
        prepare_pythonnet()

    try:
        import webview
    except Exception as e:
        log(f"pywebview is not available: {e}", e)
        set_status(reason=f"pywebview could not be imported: {e}", detail=_tb(e))
        return False

    if sys.platform == "win32":
        try:
            import clr  # noqa: F401  pythonnet loads the .NET runtime used by the WebView2 window
            log("pythonnet loaded")
        except Exception as e:
            log(f"pythonnet (clr) failed to load: {e}", e)
            set_status(reason=f"pythonnet/.NET could not be loaded: {e}", detail=_tb(e))
            return False
        if not install_webview2():
            log("WebView2 runtime is not installed and could not be installed")
            set_status(reason="Microsoft Edge WebView2 Runtime is not installed and could not be installed automatically",
                       webview2_missing=True)
            return False

    import logging
    logging.getLogger("pywebview").setLevel(logging.CRITICAL)  # missing GTK/Qt probes are reported below instead
    set_app_id()
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True

    geo = load_geometry()
    parsed = urlparse(url)
    local_origin = f"{parsed.scheme}://{parsed.netloc}"
    state = {"window": None}

    def focus():
        w = state["window"]
        if not w:
            return
        try:
            w.restore()
        except Exception:
            pass
        try:
            w.show()
        except Exception:
            pass

    control = ControlServer(focus)
    control.start()
    write_instance({"pid": os.getpid(), "control_port": control.port, "token": control.token, "mode": "window", "url": url})

    try:
        from . import config as _C
        _th = (_C.Config().get("theme", "ivory") or "ivory").lower()
    except Exception:
        _th = "ivory"
    _bg = "#FAF9F6" if _th == "ivory" else "#e9e6e5" if _th == "light" else "#030812" if _th == "jarvis" else "#0a0a0a"
    kwargs = dict(width=geo["width"], height=geo["height"], min_size=MIN_SIZE, background_color=_bg, text_select=True)
    if geo["x"] is not None and geo["y"] is not None:
        kwargs["x"] = geo["x"]
        kwargs["y"] = geo["y"]
    window = webview.create_window(TITLE, url, **kwargs)
    state["window"] = window

    def on_closed():
        try:
            save_geometry(window.width, window.height, getattr(window, "x", None), getattr(window, "y", None))
        except Exception as e:
            log(f"could not save window geometry: {e}")
        server.should_exit = True

    def on_shown():
        _force_dark_titlebar(window)
        _grant_local_media(window, local_origin)
        _guard_navigation(window, local_origin)

    window.events.closed += on_closed
    window.events.shown += on_shown

    gui = None
    if sys.platform == "win32":
        gui = "edgechromium"
    elif sys.platform == "darwin":
        gui = "cocoa"
    else:
        gui = None  # pywebview picks GTK, then Qt

    try:
        webview.start(gui=gui, icon=icon_path(), private_mode=False, storage_path=str(data_dir() / "webview"))
    except Exception as e:
        log(f"native window failed: {e}", e)
        set_status(reason=f"the app window failed to start: {e}", detail=_tb(e))
        control.stop()
        clear_instance()
        return False
    control.stop()
    clear_instance()
    server.should_exit = True
    return True
