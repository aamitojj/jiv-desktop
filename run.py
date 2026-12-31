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
            return
        port = int(cfg.get("port", 8765))
        if not a.no_browser and already_running(port):
            webbrowser.open(f"http://127.0.0.1:{port}/")
        return
    if not a.relaunched and not a.port and already_running(int(cfg.get("port", 8765))):
        # An older Jiv is already serving this port.
        if not a.no_browser:
            webbrowser.open(f"http://127.0.0.1:{int(cfg.get('port', 8765))}/")
        lock.release()
        return

    port = a.port if a.relaunched and a.port else free_port(a.port or int(cfg.get("port", 8765)))  # relaunch must keep its port
    url = f"http://127.0.0.1:{port}/" + ("#setup" if a.setup else "")
    setting = cfg.get("open_in") or "window"
    ui = desktop.choose_ui(a.no_browser, a.browser, setting)
    launcher = os.environ.get("JIV_LAUNCHER")
    relaunch = ([launcher] if launcher and os.path.exists(launcher) else [sys.executable, os.path.abspath(__file__)]) + ["--port", str(port)]
    if ui == "none": relaunch.append("--no-browser")
    if ui == "browser" and (a.browser or setting == "browser"): relaunch.append("--browser")
    relaunch.append("--relaunched")
    os.environ["JIV_PORT"] = str(port); os.environ["JIV_UI_MODE"] = ui
    os.environ["JIV_LAUNCH"] = json.dumps(relaunch)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
    print(f"Jiv Desktop running at {url}  (Ctrl+C to quit)", flush=True)
    try:
        if ui == "none":
            server.run(); return
        if ui == "window":
            threading.Thread(target=server.run, daemon=True).start()
            while not server.started: time.sleep(0.05)
            if desktop.run_window(url, server):
                return
            desktop.log("falling back to the browser")
            ui = "browser"
            os.environ["JIV_UI_MODE"] = ui
        def opener():
            while not server.started: time.sleep(0.05)
            if not a.relaunched: webbrowser.open(url)
        if not server.started:
            threading.Thread(target=server.run, daemon=True).start()
        threading.Thread(target=opener, daemon=True).start()
        # If the native window failed after the server thread started, keep serving in this process.
        while not server.should_exit:
            time.sleep(0.4)
    finally:
        desktop.clear_instance()
        lock.release()

if __name__ == "__main__": main()
