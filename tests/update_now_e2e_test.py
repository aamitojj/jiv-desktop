"""1.8.1 end-to-end 'Update now': real app process (run.py → restart through the relauncher), mocked GitHub with a signed package,
automatic detection (no button), one-click update, health check, then a BROKEN signed update that must roll back by itself.
Run: python tests/update_now_e2e_test.py"""
import hashlib, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx
SRC = Path(__file__).resolve().parent.parent; PY = sys.executable
TMP = Path(tempfile.mkdtemp(prefix="jiv-nowe2e-")); APP = TMP / "app"; DATA = TMP / "data"
shutil.copytree(SRC, APP, ignore=shutil.ignore_patterns(".venv", "__pycache__", "screenshots", "dist", "build", ".git"))
sys.path.insert(0, str(APP)); os.environ["JIV_DATA_DIR"] = str(DATA); os.environ["JIV_APP_DIR"] = str(APP)
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
KEY = Ed25519PrivateKey.generate(); PUB = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
os.environ["JIV_UPDATE_PUBKEY"] = PUB
from jiv import updater as U
import jiv
V = jiv.__version__
def bump(v, n): a = [int(x) for x in v.split(".")]; a[2] += n; return ".".join(map(str, a))
GOOD_V, BAD_V = bump(V, 1), bump(V, 2)
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
PORT, GH = free_port(), free_port()
res = []
def check(n, c, info=""): res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{info}]"), flush=True)

good = U.build_package(TMP / "good.jivupdate", GOOD_V, "## good", files={"jiv/__init__.py": f'__version__ = "{GOOD_V}"\n'.encode(), "jiv/static/whatsnew.txt": b"new!"}, private_key=KEY, min_version="1.5.1")
server_py = (APP / "jiv/server.py").read_text()
bad = U.build_package(TMP / "bad.jivupdate", BAD_V, "## broken", files={"jiv/__init__.py": f'__version__ = "{BAD_V}"\n'.encode(),
                      "jiv/server.py": (server_py + "\nraise RuntimeError('simulated broken update')\n").encode()}, private_key=KEY, min_version="1.5.1")
S = {"cur": good}
class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_GET(self):
        d = S["cur"].read_bytes(); v = GOOD_V if S["cur"] == good else BAD_V
        if self.path.startswith("/repos/"):
            body = json.dumps({"tag_name": "v" + v, "html_url": "https://example/x", "body": "notes " + v, "assets": [
                {"name": f"jiv-{v}-all-in-one.jivupdate", "size": len(d), "digest": "sha256:" + hashlib.sha256(d).hexdigest(),
                 "browser_download_url": f"http://127.0.0.1:{GH}/dl/p"}]}).encode()
        elif self.path.startswith("/dl/"): body = d
        else: self.send_response(404); self.send_header("Content-Length", "0"); self.end_headers(); return
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
srv = ThreadingHTTPServer(("127.0.0.1", GH), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
env = dict(os.environ, JIV_GITHUB_API=f"http://127.0.0.1:{GH}", JIV_HEALTH_TIMEOUT="25", JIV_UPDATE_FIRST_CHECK="2", JIV_UPDATE_INTERVAL="3600", JIV_UPDATE_BACKOFF="0.05")
app = subprocess.Popen([PY, str(APP / "run.py"), "--no-browser", "--port", str(PORT)], cwd=APP, env=env, stdout=open(TMP / "app.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
B = f"http://127.0.0.1:{PORT}"
def health(timeout=60, want=None):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            h = httpx.get(B + "/health", timeout=2).json()
            if want is None or h["version"] == want: return h
        except Exception: pass
        time.sleep(0.5)
def client():
    tok = re.search(r'jiv-token" content="([^"]+)"', httpx.get(B + "/").text).group(1)
    return httpx.Client(base_url=B, headers={"X-Jiv-Token": tok}, timeout=60)
try:
    check(f"app {V} starts", (health(40) or {}).get("version") == V)
    c = client()
    t0 = time.time(); st = {}
    while time.time() - t0 < 20:
        st = c.get("/api/updates/status").json()
        if st.get("available"): break
        time.sleep(0.5)
    check("update detected AUTOMATICALLY (no button pressed) with notify + notes", st.get("available") and st.get("notify") and st["latest"] == GOOD_V and "notes" in st["notes"], st)
    r = c.post("/api/updates/download", json={"kind": "package", "then_apply": True})
    check("Update now refused without the user's approval", r.status_code == 400)
    r = c.post("/api/updates/download", json={"kind": "package", "then_apply": True, "approved": True}); check("Update now accepted (one click)", r.status_code == 200, r.text)
    check(f"app restarted on {GOOD_V} (signature + sha256 verified, backup made)", health(90, GOOD_V) is not None)
    check("new file installed + backup exists", (APP / "jiv/static/whatsnew.txt").exists() and any((DATA / "backups").iterdir()))
    c = client(); st = c.get("/api/updates/status").json()
    check("after the update the app reports up to date", not st["available"] and st["current"] == GOOD_V, st["current"])
    # a broken (but validly signed) update must roll back automatically
    S["cur"] = bad; c.post("/api/updates/check", json={"download": False}); st = c.get("/api/updates/status").json()
    check("next version detected", st["available"] and st["latest"] == BAD_V, st)
    r = c.post("/api/updates/download", json={"kind": "package", "then_apply": True, "approved": True}); check("broken update started", r.status_code == 200)
    ok = health(120, GOOD_V) is not None; time.sleep(3)
    h = health(30)
    check("broken update ROLLED BACK automatically; app healthy on the previous version", ok and h and h["version"] == GOOD_V, h)
    log = (DATA / "updates" / "state.json").read_text() if (DATA / "updates" / "state.json").exists() else ""
    check("rollback recorded", "rolled_back" in log, log[:200])
finally:
    try: os.killpg(app.pid, 9)
    except Exception: pass
    srv.shutdown()
print(f"\n{sum(res)}/{len(res)} passed"); sys.exit(0 if all(res) else 1)
