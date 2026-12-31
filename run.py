"""Jiv Desktop launcher. python run.py [--port N] [--no-browser] [--browser]"""
import argparse, json, socket, sys, threading, time, webbrowser, os
_ROOT = os.path.dirname(os.path.abspath(sys.argv[0]))
sys.path.insert(0, _ROOT)
# 1.16.0: pywebview and, on Windows, pythonnet are vendored so an in-app update from an older
# install (which only replaces the app folder) still gets the native window.
if sys.platform == "win32":
    sys.path.insert(1, os.path.join(_ROOT, "vendor", "win32"))

def free_port(p):
    for port in range(p, p + 50):
        with socket.socket() as s:
            if os.name != "nt": s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # same as uvicorn; ignores TIME_WAIT
            try: s.bind(("127.0.0.1", port)); return port
            except OSError: continue
    raise SystemExit("No free port")

def already_running(port):
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1.5) as r: return "version" in json.loads(r.read())
    except Exception: return False

def main():
    if sys.stdout is None or sys.stderr is None:  # pythonw / --windowed exe: log to file
        from jiv.config import data_dir
        f = open(data_dir() / "jiv.log", "a", encoding="utf-8", buffering=1); sys.stdout = sys.stdout or f; sys.stderr = sys.stderr or f
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int); ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--browser", action="store_true", help="force browser even if the app window is available")
    ap.add_argument("--window", action="store_true", help="open the app window even if Settings says Browser (Retry in app window)")
    ap.add_argument("--relaunched", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--setup", action="store_true", help="open Setup Center on launch")
    a = ap.parse_args()
    import uvicorn
    from jiv.server import app, cfg
    from jiv import desktop

    lock = desktop.InstanceLock()
    if not a.relaunched and not lock.acquire():
        # Second launch: focus the existing app window. If that instance is in the browser, show it there.
        if desktop.focus_existing():
            desktop.log("second launch: focused the existing app window")
            return
        port = int(cfg.get("port", 8765))
        if not a.no_browser and already_running(port):
            desktop.log("second launch: the running Jiv has no app window (browser mode or fallback); opening the browser")
            webbrowser.open(f"http://127.0.0.1:{port}/")
        return
    if not a.relaunched and not a.port and already_running(int(cfg.get("port", 8765))):
        # An older Jiv is already serving this port.
        desktop.log("an older Jiv is already serving this port; opening the browser instead of a new app window")
        if not a.no_browser:
            webbrowser.open(f"http://127.0.0.1:{int(cfg.get('port', 8765))}/")
        lock.release()
        return

    port = a.port if a.relaunched and a.port else free_port(a.port or int(cfg.get("port", 8765)))  # relaunch must keep its port
    url = f"http://127.0.0.1:{port}/" + ("#setup" if a.setup else "")
    setting = cfg.get("open_in") or "window"
    if a.window:
        # Retry in app window: ignore a saved Browser choice and a --browser flag for this launch.
        a.browser = False
        if setting == "browser": setting = "window"
    ui = desktop.choose_ui(a.no_browser, a.browser, setting)
    launcher = os.environ.get("JIV_LAUNCHER")
    base_cmd = ([launcher] if launcher and os.path.exists(launcher) else [sys.executable, os.path.abspath(__file__)]) + ["--port", str(port)]
    relaunch = list(base_cmd)
    if ui == "none": relaunch.append("--no-browser")
    # 1.18.1: restarts after an update always reopen the app window unless Settings -> Open in is Browser.
    # A one-off --browser flag is not carried into the restart.
    if ui == "browser" and setting == "browser" and not a.window: relaunch.append("--browser")
    relaunch.append("--relaunched")
    os.environ["JIV_PORT"] = str(port); os.environ["JIV_UI_MODE"] = ui
    os.environ["JIV_LAUNCH"] = json.dumps(relaunch)
    desktop.bind_server(None)
    desktop.set_status(mode=ui, fallback=False, reason="", detail="", webview2_missing=False, setting=setting)
    desktop.log(f"launch: ui={ui} open_in={setting} browser_flag={a.browser} window_flag={a.window} relaunched={a.relaunched} argv={sys.argv[1:]}")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    print(f"Jiv Desktop running at {url}  (Ctrl+C to quit)", flush=True)
    try:
        if ui == "none":
            server.run(); return
        if ui == "window":
            threading.Thread(target=server.run, daemon=True).start()
            while not server.started: time.sleep(0.05)
            desktop.bind_server(server)
            desktop.set_status(mode="window")
            if desktop.run_window(url, server):
                desktop.set_status(mode="none")
                return
            desktop.log("falling back to the browser: " + (desktop.STATUS.get("reason") or "unknown reason"))
            ui = "browser"
            os.environ["JIV_UI_MODE"] = ui
            desktop.set_status(mode="fallback", fallback=True,
                               reason=desktop.STATUS.get("reason") or "the app window could not be started")
        desktop.bind_server(server)
        if ui == "browser" and not desktop.STATUS.get("fallback"):
            if a.browser:
                desktop.set_status(mode="browser", reason="started with --browser")
            elif setting == "browser":
                desktop.set_status(mode="browser", reason="Settings: Open in = Browser")
            else:
                desktop.set_status(mode="browser")
            desktop.log("browser mode: " + (desktop.STATUS.get("reason") or "chosen"))
        def opener():
            while not server.started: time.sleep(0.05)
            # After an update restart (--relaunched) the existing tab reloads itself, except when the
            # window failed: then nothing is showing the page, so open the browser anyway.
            if not a.relaunched or desktop.STATUS.get("fallback"): webbrowser.open(url)
        if not server.started:
            threading.Thread(target=server.run, daemon=True).start()
        threading.Thread(target=opener, daemon=True).start()
        # If the native window failed after the server thread started, keep serving in this process.
        while not server.should_exit:
            time.sleep(0.4)
    finally:
        desktop.clear_instance()
        lock.release()
        if desktop.RETRY.get("requested"):
            desktop.RETRY["requested"] = False
            spawn_window_retry(base_cmd, port)


def spawn_window_retry(base_cmd, port):
    """Start Jiv again in app-window mode once this process has released the port and the instance lock."""
    import subprocess
    cmd = list(base_cmd) + ["--window"]
    waiter = (
        "import socket,subprocess,sys,time,json\n"
        "port=int(sys.argv[1]); cmd=json.loads(sys.argv[2])\n"
        "t=time.time()+30\n"
        "while time.time()<t:\n"
        "    s=socket.socket()\n"
        "    try:\n"
        "        s.bind(('127.0.0.1', port)); s.close(); break\n"
        "    except OSError:\n"
        "        s.close(); time.sleep(0.2)\n"
        "time.sleep(0.5)\n"
        "kw={}\n"
        "if sys.platform=='win32': kw['creationflags']=0x00000008|0x00000200|0x08000000\n"
        "subprocess.Popen(cmd, **kw)\n"
    )
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        kw["start_new_session"] = True
    desktop.log("restarting in app window: " + json.dumps(cmd))
    subprocess.Popen([sys.executable, "-c", waiter, str(port), json.dumps(cmd)], **kw)

if __name__ == "__main__": main()
