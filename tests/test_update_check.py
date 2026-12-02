"""1.8.1 update checking against a mocked GitHub: found / none / rate-limited (fallback) / network failure (retries) /
bad signature (rejected) / skipped versions / beta channel / resume / auto-check loop / installer fallback / SSL + proxy.
Run: python tests/test_update_check.py"""
import asyncio, hashlib, json, os, re, socket, ssl, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
SRC = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="jiv-updchk-"))
os.environ["JIV_DATA_DIR"] = str(TMP / "data"); os.environ["JIV_APP_DIR"] = str(TMP / "app")
os.environ["JIV_UPDATE_BACKOFF"] = "0.01"
(TMP / "app").mkdir()
sys.path.insert(0, str(SRC))
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization
KEY, OTHER = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
os.environ["JIV_UPDATE_PUBKEY"] = KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
import httpx
from jiv import updater as U, releases as R, update_manager as UM
from jiv.config import Config
import jiv
V = jiv.__version__
def bump(v, n=1): a = [int(x) for x in v.split(".")]; a[2] += n; return ".".join(map(str, a))
NEXT, NEXT2 = bump(V), bump(V, 2)

res = []
def check(n, c, info=""): res.append(bool(c)); print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{info}]"))
def run(coro): return asyncio.run(coro)

# ------------------------------------------------------------------ packages
def pkg(path, version, key=KEY):
    return U.build_package(Path(path), version, f"## {version}\n- things", files={"jiv/static/x.txt": version.encode()}, private_key=key, min_version="1.5.1")
P_GOOD = pkg(TMP / "good.jivupdate", NEXT); P_BAD = pkg(TMP / "bad.jivupdate", NEXT, OTHER); P_N2 = pkg(TMP / "n2.jivupdate", NEXT2)
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
EXE = b"MZ" + b"\0" * 5000

# ------------------------------------------------------------------ mock GitHub (real HTTP so retries/ETag/Range are real)
S = {}
def reset(**kw):
    S.clear()
    S.update(mode="ok", fail_n=0, hits={}, tag="v" + NEXT, notes=f"## What's new in {NEXT}\n- fast checks", prerelease_list=False, manifest=True,
             files={"good": P_GOOD.read_bytes(), "bad": P_BAD.read_bytes(), "n2": P_N2.read_bytes(), "exe": EXE}, pkg="good", with_pkg=True, with_exe=True,
             digest=True, drop_after=0, dropped=0, etag_hits=[], atom_tags=["v" + NEXT], min_version="", seen=[])
    S.update(kw)
def hit(k): S["hits"][k] = S["hits"].get(k, 0) + 1; return S["hits"][k]

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def _send(self, code, body=b"", ctype="application/json", extra=None):
        if isinstance(body, (dict, list)): body = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items(): self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def _asset(self, key, name):
        data = S["files"][key]; rng = self.headers.get("Range"); S["seen"].append(("asset", name, rng))
        start = 0; code = 200
        if rng and (m := re.match(r"bytes=(\d+)-", rng)): start = int(m.group(1)); code = 206 if start else 200
        if start >= len(data) and start: return self._send(416)
        body = data[start:]
        self.send_response(code); self.send_header("Content-Type", "application/octet-stream")
        if code == 206: self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
        self.send_header("Content-Length", str(len(body))); self.end_headers()
        if S["drop_after"] and not S["dropped"] and not start:
            S["dropped"] = 1; self.wfile.write(body[:S["drop_after"]]); self.wfile.flush(); self.close_connection = True
            try: self.connection.shutdown(socket.SHUT_RDWR)
            except Exception: pass
            return
        self.wfile.write(body)
    def release_json(self, tag, pre=False):
        v = tag.lstrip("v"); base = f"http://127.0.0.1:{PORT}/dl"; assets = []
        key = S["pkg"]
        if S["with_pkg"]:
            a = {"name": f"jiv-{v}-all-in-one.jivupdate", "size": len(S["files"][key]), "browser_download_url": f"{base}/{key}/jiv-{v}-all-in-one.jivupdate"}
            if S["digest"]: a["digest"] = "sha256:" + hashlib.sha256(S["files"][key]).hexdigest()
            assets.append(a)
        if S["with_exe"]: assets.append({"name": "JivSetup.exe", "size": len(EXE), "browser_download_url": f"{base}/exe/JivSetup.exe"})
        return {"tag_name": tag, "html_url": f"https://github.com/o/r/releases/tag/{tag}", "body": S["notes"], "prerelease": pre, "draft": False, "assets": assets}
    def do_GET(self):
        path = self.path; S["seen"].append(("GET", path))
        if S.get("web_down") and not path.startswith("/repos/") and not path.startswith("/dl/"): return self._send(503, b"down", "text/plain")
        if path.startswith("/repos/o/r/releases"):
            n = hit("api")
            if S["mode"] == "ratelimit":
                return self._send(403, {"message": "API rate limit exceeded for 1.2.3.4."}, extra={"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 1800)})
            if S["mode"] == "blocked": return self._send(403, b"<html>Blocked by firewall</html>", "text/html")
            if S["mode"] == "fail503" or (S["mode"] == "flaky" and n <= S["fail_n"]): return self._send(503, {"message": "unavailable"})
            if S["mode"] == "drop" or (S["mode"] == "dropn" and n <= S["fail_n"]):
                self.close_connection = True; self.connection.shutdown(socket.SHUT_RDWR); return
            if S["mode"] == "empty": return self._send(404, {"message": "Not Found"})
            if "per_page" in path:
                lst = [self.release_json("v" + NEXT)]
                if S["prerelease_list"]: lst.insert(0, self.release_json("v" + NEXT2 + "-beta.1", True))
                body = json.dumps(lst).encode(); tag = "list"
            else:
                body = json.dumps(self.release_json(S["tag"])).encode(); tag = S["tag"] + S["notes"]
            etag = '"' + hashlib.md5((tag + str(S["with_pkg"])).encode()).hexdigest() + '"'
            if self.headers.get("If-None-Match") == etag:
                S["etag_hits"].append(path); return self._send(304, b"", extra={"ETag": etag})
            return self._send(200, body, extra={"ETag": etag, "X-RateLimit-Remaining": "50", "X-RateLimit-Limit": "60", "X-RateLimit-Reset": str(int(time.time()) + 3000)})
        if path.endswith("/releases/latest/download/latest.json") or re.search(r"/releases/download/[^/]+/latest\.json$", path):
            hit("latest.json")
            if not S["manifest"]: return self._send(404, b"nope", "text/plain")
            v = S["tag"].lstrip("v"); base = f"http://127.0.0.1:{PORT}/dl"
            return self._send(200, {"schema": 1, "version": v, "tag": S["tag"], "prerelease": False, "notes": "MANIFEST NOTES " + v, "min_version": S["min_version"],
                                    "url": f"https://github.com/o/r/releases/tag/{S['tag']}",
                                    "package": {"name": f"jiv-{v}-all-in-one.jivupdate", "url": f"{base}/{S['pkg']}/jiv-{v}-all-in-one.jivupdate", "size": len(S["files"][S["pkg"]]),
                                                "sha256": hashlib.sha256(S["files"][S["pkg"]]).hexdigest()},
                                    "installer": {"name": "JivSetup.exe", "url": f"{base}/exe/JivSetup.exe", "size": len(EXE), "sha256": hashlib.sha256(EXE).hexdigest()}})
        if path.endswith("/o/r/releases/latest"):
            hit("redirect"); return self._send(302, b"", extra={"Location": f"/o/r/releases/tag/{S['tag']}"})
        if path.endswith("/o/r/releases.atom"):
            hit("atom"); ent = "".join(f'<entry><link rel="alternate" href="https://github.com/o/r/releases/tag/{t}"/></entry>' for t in S["atom_tags"])
            return self._send(200, f'<feed>{ent}</feed>'.encode(), "application/atom+xml")
        m = re.match(r"/o/r/releases/(?:latest/download|download/[^/]+)/(.+)$", path)
        if m:
            nm = m.group(1); hit("direct:" + nm)
            if nm.endswith(".jivupdate") and S["with_pkg"]: return self._asset(S["pkg"], nm)
            if nm == "JivSetup.exe" and S["with_exe"]: return self._asset("exe", nm)
            return self._send(404, b"nf", "text/plain")
        m = re.match(r"/dl/(\w+)/(.+)$", path)
        if m: hit("dl:" + m.group(1)); return self._asset(m.group(1), m.group(2))
        self._send(404, b"nf", "text/plain")
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); PORT = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["JIV_GITHUB_API"] = f"http://127.0.0.1:{PORT}"

cfg = Config()
def setv(v):
    for m in (jiv, U, UM): m.__version__ = v
def fresh():
    """new manager with clean state + http cache"""
    for f in (TMP / "data" / "updates").glob("*.json"): f.unlink()
    cfg.update({"update_skipped_version": "", "update_channel": "stable", "update_auto_check": True, "update_repo": "o/r"})
    return UM.UpdateManager(cfg)

# ------------------------------------------------------------------ versions
check("version order: release > rc > beta > alpha", R.vkey("1.8.1") > R.vkey("1.8.1-rc.2") > R.vkey("1.8.1-beta.3") > R.vkey("1.8.1-alpha") > R.vkey("1.8.0"))
check("pre-release of next version is newer than current stable (old bug: beta.2 > release)", R.vkey("1.9.0-beta.1") > R.vkey("1.8.1") and R.vkey("1.8.1-beta.2") < R.vkey("1.8.1"))
check("tag prefixes cleaned", R.clean_tag("v1.8.1") == "1.8.1" and R.clean_tag("jiv-1.8.1") == "1.8.1")
check("updater.vtuple uses the same ordering", U.vtuple("1.8.1-beta.2") < U.vtuple("1.8.1") and U.bump_patch("1.8.1") == "1.8.2")

# ------------------------------------------------------------------ update found
setv(V); reset(); m = fresh(); pub = run(m.check(manual=True))
check("update found: available, version, notes, source", pub["last_ok"] and pub["available"] and pub["latest"] == NEXT and "fast checks" in pub["notes"] and pub["source"] == "GitHub API", pub)
check("update found: package + installer + sha256 from API digest", pub["package"]["sha256"] == sha(P_GOOD) and pub["installer"]["name"] == "JivSetup.exe" and not pub["needs_installer"])
check("update found: notify true, not skipped, last_checked set", pub["notify"] and not pub["skipped"] and pub["last_checked"] > 0 and pub["status"] == "available")
# background download + verification
r = run(m.run_download("package")); check("download verified + staged (signed)", r["state"] == "ready" and r["signed"] and r.get("staged_id"), r)
sid = r["staged_id"]; meta = U.staged(sid)[1]; check("staged package is ok + signed + right version", meta["ok"] and meta["signed"] and meta["manifest"]["version"] == NEXT)
U.discard(sid)

# ------------------------------------------------------------------ none found
setv(NEXT); m = fresh(); pub = run(m.check())
check("none found: up to date", pub["last_ok"] and not pub["available"] and not pub["notify"] and pub["status"] == "uptodate", pub)
setv(V)

# ------------------------------------------------------------------ no releases
reset(mode="empty"); m = fresh(); pub = run(m.check(manual=True))
check("no releases → not_found (no fallback noise)", not pub["last_ok"] and pub["last_error"]["kind"] == "not_found", pub["last_error"])

# ------------------------------------------------------------------ ETag
reset(); m = fresh(); run(m.check()); pub = run(m.check())
check("ETag: second check is a 304 (free) and still reports the update", S["etag_hits"] and "cached" in pub["source"] and pub["available"], (S["etag_hits"], pub["source"]))

# ------------------------------------------------------------------ rate limited → fallbacks
reset(mode="ratelimit"); m = fresh(); pub = run(m.check(manual=True))
check("rate limited → falls back to latest.json", pub["last_ok"] and pub["available"] and pub["source"] == "latest.json (fallback)" and pub["via_fallback"], pub["source"])
check("rate limited → plain-language warning", "rate-limited" in pub["warning"] and "fallback" in pub["warning"], pub["warning"])
check("fallback package carries sha256 + notes from latest.json", pub["package"]["sha256"] == sha(P_GOOD) and "MANIFEST NOTES" in pub["notes"])
r = run(m.run_download("package")); check("download via fallback asset URL works + verifies", r["state"] == "ready" and r["signed"], r); U.discard(r["staged_id"])
reset(mode="ratelimit", manifest=False); m = fresh(); pub = run(m.check())
check("no latest.json → falls back to the releases/latest redirect + direct asset URL",
      pub["last_ok"] and pub["latest"] == NEXT and "redirect" in pub["source"] and pub["package"]["url"].endswith(f"/releases/latest/download/jiv-{NEXT}-all-in-one.jivupdate")
      and pub["installer"] and pub["notes_missing"], pub)
r = run(m.run_download("package")); check("redirect fallback: package downloads (no digest, signature still verified)", r["state"] == "ready" and r["signed"], r); U.discard(r["staged_id"])
reset(mode="ratelimit", manifest=False, with_pkg=False, with_exe=False); m = fresh(); pub = run(m.check())
check("redirect fallback with no assets still reports the version", pub["available"] and pub["package"] is None and pub["needs_installer"] is True)
reset(mode="ratelimit", web_down=True); m = fresh(); pub = run(m.check(manual=True))
check("rate limited and fallback unusable → clear rate-limit error with reset time", not pub["last_ok"] and pub["last_error"]["kind"] == "rate_limited" and re.search(r"resets at \d\d:\d\d", pub["last_error"]["message"]) and "fallback" in pub["last_error"]["detail"], pub["last_error"])
reset(mode="blocked"); m = fresh(); pub = run(m.check())
check("API blocked (403 HTML) → fallback used", pub["last_ok"] and pub["via_fallback"] and "blocked" in pub["warning"], pub)

# ------------------------------------------------------------------ network failures: retries with backoff
reset(mode="flaky", fail_n=2); m = fresh(); t0 = time.time(); pub = run(m.check())
check("503 twice then OK → retried and succeeded (no fallback needed)", pub["last_ok"] and S["hits"]["api"] == 3 and not pub["via_fallback"] and pub["source"] == "GitHub API", (S["hits"], pub["source"]))
reset(mode="dropn", fail_n=1); m = fresh(); pub = run(m.check())
check("connection dropped once → retried", pub["last_ok"] and S["hits"]["api"] == 2, S["hits"])
reset(mode="fail503", manifest=False); m = fresh(); pub = run(m.check(manual=True))
check("API down for good → 3 attempts, then fallback", S["hits"]["api"] == 3 and S["hits"].get("redirect") and pub["last_ok"] and pub["via_fallback"], S["hits"])
reset(mode="drop"); S["manifest"] = False; S["tag"] = "x"
dead = socket.socket(); dead.bind(("127.0.0.1", 0)); dport = dead.getsockname()[1]; dead.close()
os.environ["JIV_GITHUB_API"] = f"http://127.0.0.1:{dport}"; m = fresh(); pub = run(m.check(manual=True))
check("nothing reachable → plain-language 'offline' error, previous state kept", not pub["last_ok"] and pub["last_error"]["kind"] == "offline" and "internet" in pub["last_error"]["message"], pub["last_error"])
check("failed check schedules a sooner retry, not the full interval", m.fails == 1 and m.retry_delay() <= 600 and m.next_check() < time.time() + 700)
os.environ["JIV_GITHUB_API"] = f"http://127.0.0.1:{PORT}"
check("error classification: ssl / timeout / proxy",
      R.classify(httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] bad")).kind == "ssl" and R.classify(httpx.ReadTimeout("t")).kind == "timeout" and R.classify(httpx.ProxyError("x")).kind == "proxy")

# ------------------------------------------------------------------ bad signature / bad hash rejected
reset(pkg="bad"); m = fresh(); pub = run(m.check())
r = run(m.run_download("package")); left = [x for x in U.staged_list() if x.get("release") == NEXT]
check("package signed with another key is REJECTED", r["state"] == "error" and r.get("rejected") and "BAD SIGNATURE" in r["message"] and not left, r)
check("rejected package is not left staged", not left)
reset(); m = fresh(); run(m.check()); S["files"]["good"] = S["files"]["good"][:-1] + b"X"      # digest says otherwise
r = run(m.run_download("package")); check("download whose sha256 ≠ published digest is discarded", r["state"] == "error" and r["error_kind"] == "integrity", r)
check("no partial file left after integrity failure", not list((TMP / "data" / "updates" / "downloads").glob("*")))

# ------------------------------------------------------------------ skipped versions
reset(); setv(V); m = fresh(); run(m.check()); m.skip(NEXT); pub = m.public()
check("skipped version: still 'available' but no notification", pub["available"] and pub["skipped"] and not pub["notify"] and pub["skipped_version"] == NEXT)
S["tag"] = "v" + NEXT2; S["files"]["good"] = P_N2.read_bytes(); pub = run(m.check())
check("a newer version than the skipped one notifies again", pub["latest"] == NEXT2 and pub["notify"] and not pub["skipped"], pub["latest"])
m.skip(""); check("un-skip", m.public()["skipped_version"] == "")

# ------------------------------------------------------------------ channels
reset(prerelease_list=True); m = fresh(); pub = run(m.check())
check("stable channel ignores pre-releases", pub["latest"] == NEXT and not pub["prerelease"], pub["latest"])
cfg.update({"update_channel": "beta"}); m = UM.UpdateManager(cfg); pub = run(m.check())
check("beta channel picks the newest pre-release", pub["latest"] == NEXT2 + "-beta.1" and pub["prerelease"] and pub["available"] and pub["channel"] == "beta", pub["latest"])
S["tag"] = "v" + NEXT2 + "-beta.1"; S["mode"] = "ratelimit"; S["atom_tags"] = ["v" + NEXT, "v" + NEXT2 + "-beta.1"]; S["manifest"] = False
pub = run(m.check()); check("beta fallback uses releases.atom + direct URL", pub["last_ok"] and pub["latest"] == NEXT2 + "-beta.1" and "atom" in pub["source"], (pub["source"], pub["last_error"]))
cfg.update({"update_channel": "stable"}); m = fresh(); m.rel = {"version": NEXT2 + "-beta.1", "prerelease": True, "package": None}
check("a beta release is never offered on the stable channel", not m.public()["available"])

# ------------------------------------------------------------------ resume
reset(drop_after=3000); m = fresh(); run(m.check()); S["files"]["good"] = P_GOOD.read_bytes() + os.urandom(0)
big = os.urandom(300000)
import io, zipfile
b = io.BytesIO()
with zipfile.ZipFile(b, "w") as z: z.writestr("junk", big)
S["files"]["good"] = P_GOOD.read_bytes()                # real package; use R.download directly with a big blob for the resume test
S["files"]["exe"] = b"MZ" + os.urandom(400000); EXE_BIG = S["files"]["exe"]; S["dropped"] = 0; S["drop_after"] = 100000
dest = TMP / "dl" / "JivSetup.exe"; prog = []
out = run(R.download(f"http://127.0.0.1:{PORT}/dl/exe/JivSetup.exe", dest, len(EXE_BIG), hashlib.sha256(EXE_BIG).hexdigest(), on_progress=lambda d, t, s: prog.append((d, t))))
ranges = [x[2] for x in S["seen"] if x[0] == "asset"]
check("dropped connection resumes with a Range request and the final sha256 matches", dest.read_bytes() == EXE_BIG and any(r and r.startswith("bytes=") and r != "bytes=0-" for r in ranges), ranges)
check("progress callback reported monotonic bytes up to the total", prog and prog[-1][0] == len(EXE_BIG) and all(prog[i][0] <= prog[i + 1][0] for i in range(len(prog) - 1)))
S["files"]["exe"] = EXE

# ------------------------------------------------------------------ installer fallback + min_version
reset(with_pkg=False); m = fresh(); pub = run(m.check())
check("only an exe on the release → installer fallback", pub["available"] and pub["package"] is None and pub["installer"] and pub["needs_installer"])
r = run(m.run_download("installer")); check("installer downloads, is a Windows program, path returned", r["state"] == "ready" and Path(r["path"]).read_bytes()[:2] == b"MZ", r)
reset(mode="ratelimit", min_version="9.0.0"); m = fresh(); pub = run(m.check())
check("latest.json min_version above installed → installer path", pub["needs_installer"] and pub["min_version"] == "9.0.0")
reset(); m = fresh(); run(m.check()); setv("1.5.0")
r = run(m.run_download("package")); check("package min_version 1.5.1 not met → 'use the installer' message", r["state"] == "error" and "installer" in r["message"].lower() and m.public()["needs_installer"], r)
setv(V)
reset(); setv("1.5.1"); m = fresh(); run(m.check()); r = run(m.run_download("package"))
check("1.5.1 → latest cumulative package verifies (min_version 1.5.1 behaviour kept)", r["state"] == "ready"); U.discard(r["staged_id"]); setv(V)

# ------------------------------------------------------------------ automatic checking (no button press)
reset(); m = fresh(); os.environ["JIV_UPDATE_FIRST_CHECK"] = "0.2"; found = []
async def hook(mm): found.append(mm.public()["latest"])
m.auto_hook = hook
async def auto():
    t = asyncio.create_task(m.loop()); await asyncio.sleep(1.5); t.cancel(); return m.public()
pub = run(auto())
check("auto-check runs by itself shortly after launch (no button) and calls the hook", pub["last_checked"] > 0 and pub["available"] and found == [NEXT], (pub["last_checked"], found))
check("auto-check default: on, every 6 h, stable", pub["auto_check"] and pub["interval_hours"] == 6 and pub["channel"] == "stable")
reset(); cfg.update({"update_auto_check": False}); m = UM.UpdateManager(cfg); m.last_checked = 0
pub = run(auto()); check("off switch: no automatic check", S["hits"].get("api", 0) == 0 and pub["last_checked"] == 0 and pub["next_check"] == 0)
cfg.update({"update_auto_check": True, "update_check_hours": 24}); check("interval is configurable", UM.UpdateManager(cfg).interval_secs() == 24 * 3600)
cfg.update({"update_check_hours": 6})

# ------------------------------------------------------------------ SSL / proxy plumbing
ctx = R.make_ssl_context(); check("certifi CA bundle is used for SSL", ctx.verify_mode == ssl.CERT_REQUIRED and ctx.cert_store_stats()["x509_ca"] > 50, ctx.cert_store_stats())
os.environ["HTTPS_PROXY"] = "http://127.0.0.1:9"
async def prox():
    n = R.Net(); c = n.client(); ok = bool(c._mounts) ; await n.aclose(); return ok
check("system/env proxy settings are honoured", run(prox()))
del os.environ["HTTPS_PROXY"]
async def badproxy():
    n = R.Net(proxy="http://127.0.0.1:%d" % dport, attempts=2)
    try: await n.request("GET", "https://example.invalid/x")
    except R.CheckError as e: return e.kind
    finally: await n.aclose()
check("explicit proxy that is down → proxy/offline error, not a crash", run(badproxy()) in ("proxy", "offline", "network"))

# ------------------------------------------------------------------ legacy wrapper still works
reset(); setv(V); out = run(U.check_github("o/r", download=True))
check("legacy check_github wrapper (download+stage) still works", out["available"] and out["staged"]["ok"] and out["latest"] == NEXT, out); U.discard(out["staged"]["id"])

print(f"\n{sum(res)}/{len(res)} passed"); srv.shutdown(); sys.exit(0 if all(res) else 1)
