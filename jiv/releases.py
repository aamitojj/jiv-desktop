"""Jiv 1.8.1: robust release discovery + resumable download (no Jiv imports except config → safe to unit-test).

Order of attempts for "is there a newer Jiv?":
  1. GitHub REST API  (ETag / If-None-Match cache, retries with backoff, timeouts, certifi, system proxy)
  2. when the API is rate-limited (60/h per network), blocked, or down:
       a. <repo>/releases/latest/download/latest.json   (optional manifest published with every release)
       b. the github.com  /releases/latest  redirect  → tag → direct asset URLs
     (beta channel: releases.atom → newest tag → releases/download/<tag>/…)
Every failure is turned into a CheckError with a plain-language message."""
import asyncio, hashlib, json, os, random, re, socket, ssl, time
from pathlib import Path
from urllib.parse import quote
import httpx
from .config import data_dir

DEFAULT_API = "https://api.github.com"
DEFAULT_WEB = "https://github.com"
UA = "JivDesktop-updater"
MAX_PACKAGE = 60 * 1024 * 1024
MAX_INSTALLER = 500 * 1024 * 1024

def api_base(): return os.environ.get("JIV_GITHUB_API", DEFAULT_API).rstrip("/")
def web_base():
    """github.com (for the fallback). If only JIV_GITHUB_API is overridden (tests), the same server is used for both."""
    if os.environ.get("JIV_GITHUB_WEB"): return os.environ["JIV_GITHUB_WEB"].rstrip("/")
    if os.environ.get("JIV_GITHUB_API"): return os.environ["JIV_GITHUB_API"].rstrip("/")
    return DEFAULT_WEB

# ---------------------------------------------------------------- versions
_STAGES = {"dev": 0, "a": 1, "alpha": 1, "b": 2, "beta": 2, "pre": 2, "preview": 2, "rc": 3, "c": 3}

def vkey(v):
    """Sortable version key. 1.8.1 > 1.8.1-rc.2 > 1.8.1-beta.3 > 1.8.1-alpha > 1.8.0.  Never raises."""
    s = str(v or "0").strip()
    m = re.search(r"(\d+(?:\.\d+)*)(.*)$", s)
    if not m: return (0, 0, 0, 0, 9, 0)
    nums = tuple(int(x) for x in m.group(1).split("."))[:4]
    nums += (0,) * (4 - len(nums))
    rest = m.group(2).strip()
    if not rest or rest.startswith("+"): return nums + (9, 0)
    m2 = re.match(r"[-._ ]*([A-Za-z]+)[-._ ]*(\d*)", rest)
    if not m2: return nums + (9, 0)
    return nums + (_STAGES.get(m2.group(1).lower(), 2), int(m2.group(2) or 0))

def is_prerelease(v):
    return vkey(v)[4] != 9

def clean_tag(t): return re.sub(r"^[^\d]*", "", str(t or "").strip())   # "v1.8.1" / "jiv-1.8.1" -> "1.8.1"

def parse_repo(s):
    s = (s or "").strip().rstrip("/")
    m = re.search(r"(?:github\.com[/:])?([\w.-]+)/([\w.-]+?)(?:\.git)?$", s)
    if not m: raise ValueError("Repository must look like owner/repo or https://github.com/owner/repo")
    return m.group(1), m.group(2)

# ---------------------------------------------------------------- errors
HINTS = {
    "offline": "Can't reach GitHub. Check your internet connection (or DNS). Jiv will try again automatically.",
    "timeout": "GitHub didn't answer in time. Your connection may be slow or a firewall is delaying it. Jiv will retry.",
    "ssl": "A secure connection to GitHub couldn't be made. Check that your PC's date and time are correct, and whether antivirus, a firewall or a VPN is intercepting HTTPS.",
    "proxy": "The proxy server refused or couldn't be reached. Check your system proxy, or set / clear the proxy under Update settings.",
    "rate_limited": "GitHub allows only 60 checks per hour per network address without signing in. Jiv uses a fallback when it can and will try again later.",
    "blocked": "GitHub refused the request. A firewall, proxy or network filter may be blocking api.github.com.",
    "not_found": "No release was found. The repository may have no releases yet, or it is private or misspelled.",
    "server": "GitHub is having trouble right now (server error). Jiv will try again later.",
    "bad_response": "GitHub's answer wasn't in the expected format. Jiv will try again later.",
    "integrity": "The downloaded file did not match its published checksum, so it was thrown away. Try again.",
    "disk": "Jiv couldn't write the downloaded file. Check free disk space.",
    "network": "The connection to GitHub was interrupted. Jiv will try again later.",
}

class CheckError(Exception):
    def __init__(self, kind, message=None, detail="", reset=None):
        self.kind, self.detail, self.reset = kind, detail, reset
        self.message = message or HINTS.get(kind, "Update check failed.")
        super().__init__(self.message)

def _chain(e):
    seen = []
    while e is not None and e not in seen: seen.append(e); e = e.__cause__ or e.__context__
    return seen

def classify(e):
    if isinstance(e, CheckError): return e
    ch = _chain(e)
    parts = []
    for x in ch:
        s = str(x).strip()
        if s and s not in parts: parts.append(s)
    txt = " | ".join(parts)
    if any(isinstance(x, ssl.SSLError) for x in ch) or "CERTIFICATE_VERIFY_FAILED" in txt or "SSL" in type(e).__name__:
        return CheckError("ssl", detail=txt[:200])
    if isinstance(e, httpx.ProxyError) or "proxy" in txt.lower(): return CheckError("proxy", detail=txt[:200])
    if isinstance(e, httpx.TimeoutException): return CheckError("timeout", detail=txt[:200])
    if any(isinstance(x, socket.gaierror) for x in ch) or "name or service not known" in txt.lower() or "getaddrinfo" in txt.lower():
        return CheckError("offline", detail=txt[:200])
    if isinstance(e, httpx.ConnectError): return CheckError("offline", detail=txt[:200])
    return CheckError("network", detail=f"{type(e).__name__}: {txt[:160]}")

def _fmt_time(t):
    return time.strftime("%H:%M", time.localtime(t))

# ---------------------------------------------------------------- HTTP
_RATE = {"remaining": None, "reset": 0, "limit": None}      # last X-RateLimit-* seen from the API (in memory)
def rate_info(): return dict(_RATE)

def _note_rate(r):
    try:
        if "x-ratelimit-remaining" in r.headers:
            _RATE.update(remaining=int(r.headers["x-ratelimit-remaining"]), reset=int(r.headers.get("x-ratelimit-reset", 0)),
                         limit=int(r.headers.get("x-ratelimit-limit", 60)))
    except Exception: pass

def make_ssl_context(system=False):
    """certifi's CA bundle by default (works in the embedded Python, which has no OS-integrated bundle);
    the OS trust store (Windows certificate store - corporate proxies) as the fallback."""
    if not system:
        try:
            import certifi
            return ssl.create_default_context(cafile=certifi.where())
        except Exception: pass
    return ssl.create_default_context()

class Net:
    """Small async HTTP helper: timeouts, retries with exponential backoff, certifi → OS-store SSL fallback, system/explicit proxy."""
    def __init__(self, proxy="", attempts=None, backoff=None):
        self.attempts = int(os.environ.get("JIV_UPDATE_RETRIES", attempts or 3))
        self.backoff = float(os.environ.get("JIV_UPDATE_BACKOFF", 1.5 if backoff is None else backoff))
        self.proxy = (proxy or "").strip()
        self.system_ca = False; self.retries_used = 0; self._c = None

    def client(self):
        if self._c is None:
            kw = dict(headers={"User-Agent": UA, "Accept": "application/vnd.github+json"}, follow_redirects=True,
                      timeout=httpx.Timeout(connect=10, read=25, write=25, pool=10), verify=make_ssl_context(self.system_ca))
            if self.proxy: kw["proxy"] = self.proxy      # otherwise httpx honours HTTP(S)_PROXY / NO_PROXY and the OS proxy settings
            self._c = httpx.AsyncClient(**kw)
        return self._c

    async def aclose(self):
        if self._c is not None:
            try: await self._c.aclose()
            except Exception: pass
            self._c = None

    async def sleep(self, i):
        await asyncio.sleep(self.backoff * (2 ** i) * (0.75 + random.random() * 0.5))

    async def request(self, method, url, headers=None, follow=True, retry=True, **kw):
        last = None; n = self.attempts if retry else 1; i = 0; ssl_switched = False
        while i < n:
            try:
                r = await self.client().request(method, url, headers=headers, follow_redirects=follow, **kw)
            except httpx.HTTPError as e:
                last = classify(e)
                if last.kind == "ssl" and not self.system_ca and not ssl_switched:   # try the OS trust store once, same attempt
                    ssl_switched = True; self.system_ca = True; await self.aclose(); continue
                if last.kind in ("ssl", "proxy"): raise last
            else:
                if r.status_code in (500, 502, 503, 504): last = CheckError("server", detail=f"HTTP {r.status_code}")
                else: return r
            i += 1; self.retries_used += 1 if i < n else 0
            if i < n: await self.sleep(i - 1)
        raise last or CheckError("network")

    async def probe(self, url):
        """Does this URL exist? (GET with Range 0-0, body not read). Returns (ok, total_size or 0)."""
        try:
            async with self.client().stream("GET", url, headers={"Range": "bytes=0-0", "Accept": "*/*"}) as r:
                if r.status_code not in (200, 206): return False, 0
                cr = r.headers.get("content-range", ""); m = re.search(r"/(\d+)$", cr)
                return True, int(m.group(1)) if m else int(r.headers.get("content-length", 0) or 0)
        except httpx.HTTPError: return False, 0

# ---------------------------------------------------------------- ETag cache
def _cache_file(): p = data_dir() / "updates"; p.mkdir(parents=True, exist_ok=True); return p / "http-cache.json"
def _cache_load():
    try: return json.loads(_cache_file().read_text("utf-8"))
    except Exception: return {}
def _cache_save(c):
    try:
        while len(c) > 8: c.pop(next(iter(c)))
        _cache_file().write_text(json.dumps(c), "utf-8")
    except Exception: pass

def _raise_for_api(r):
    """Turn a GitHub API response into a CheckError (or return)."""
    if r.status_code < 400: return
    text = (r.text or "")[:400]; low = text.lower()
    if r.status_code in (403, 429) and (r.headers.get("x-ratelimit-remaining") == "0" or "rate limit" in low or r.headers.get("retry-after")):
        reset = int(r.headers.get("x-ratelimit-reset", 0) or 0) or (time.time() + float(r.headers.get("retry-after", 3600) or 3600))
        raise CheckError("rate_limited", f"GitHub's rate limit for this network was reached (60 checks/hour without sign-in). It resets at {_fmt_time(reset)}.",
                         detail=text[:120], reset=reset)
    if r.status_code == 404: raise CheckError("not_found")
    if r.status_code in (401, 403, 407, 451): raise CheckError("blocked", detail=f"HTTP {r.status_code}")
    raise CheckError("server", detail=f"HTTP {r.status_code}")

async def get_json_cached(net, url):
    """Returns (json, from_cache). Sends If-None-Match so an unchanged answer (304) costs no rate limit."""
    cache = _cache_load(); ent = cache.get(url); h = {}
    if ent and ent.get("etag"): h["If-None-Match"] = ent["etag"]
    r = await net.request("GET", url, headers=h)
    _note_rate(r)
    if r.status_code == 304 and ent: return ent["body"], True
    _raise_for_api(r)
    try: body = r.json()
    except Exception: raise CheckError("bad_response", detail=(r.text or "")[:100])
    if r.headers.get("etag"): cache[url] = {"etag": r.headers["etag"], "body": body, "t": time.time()}; _cache_save(cache)
    return body, False

# ---------------------------------------------------------------- picking assets
def _sha(a):
    d = a.get("digest") or a.get("sha256") or ""
    return d.split(":", 1)[1].lower() if d.startswith("sha256:") else (d.lower() if re.fullmatch(r"[0-9a-fA-F]{64}", d or "") else "")

def pick_package(assets):
    """All-in-one (cumulative) package first, then the biggest."""
    pk = [a for a in assets if a.get("name", "").lower().endswith(".jivupdate")]
    pk.sort(key=lambda a: ("all-in-one" in a["name"].lower(), a.get("size", 0)), reverse=True)
    return pk[0] if pk else None

def pick_installer(assets):
    return next((a for a in assets if re.match(r"(?i)^JivSetup.*\.exe$", a.get("name", ""))), None)

def _asset(a):
    return {"name": a["name"], "url": a.get("browser_download_url") or a.get("url", ""), "size": a.get("size", 0), "sha256": _sha(a)} if a else None

def release_from_api(rel):
    tag = rel.get("tag_name") or ""
    assets = rel.get("assets") or []
    manifest = next((a for a in assets if a.get("name", "").lower() == "latest.json"), None)
    return {"tag": tag, "version": clean_tag(tag), "prerelease": bool(rel.get("prerelease")) or is_prerelease(clean_tag(tag)),
            "notes": rel.get("body") or "", "url": rel.get("html_url") or "", "published": rel.get("published_at") or "",
            "package": _asset(pick_package(assets)), "installer": _asset(pick_installer(assets)), "min_version": "",
            "manifest_url": (manifest or {}).get("browser_download_url", "")}

def release_from_manifest(m, repo_url):
    """latest.json (schema 1):
    {"schema":1,"version":"1.8.1","tag":"v1.8.1","prerelease":false,"published":"…","notes":"markdown","min_version":"1.5.1",
     "url":"https://github.com/o/r/releases/tag/v1.8.1",
     "package":{"name","url","size","sha256"},"installer":{"name","url","size","sha256"}}"""
    if not isinstance(m, dict) or not m.get("version"): raise CheckError("bad_response", detail="latest.json has no version")
    def a(x): return {"name": x["name"], "url": x["url"], "size": int(x.get("size", 0) or 0), "sha256": (x.get("sha256") or "").lower()} if isinstance(x, dict) and x.get("name") and x.get("url") else None
    ver = clean_tag(m["version"])
    return {"tag": m.get("tag") or "v" + ver, "version": ver, "prerelease": bool(m.get("prerelease")) or is_prerelease(ver),
            "notes": m.get("notes") or "", "url": m.get("url") or f"{repo_url}/releases/tag/{m.get('tag') or 'v' + ver}",
            "published": m.get("published") or "", "package": a(m.get("package")), "installer": a(m.get("installer")),
            "min_version": str(m.get("min_version") or ""), "manifest_url": ""}

# ---------------------------------------------------------------- discovery
async def _via_api(net, owner, name, channel):
    base = f"{api_base()}/repos/{owner}/{name}"
    if channel == "beta":
        data, cached = await get_json_cached(net, f"{base}/releases?per_page=20")
        rels = [r for r in (data if isinstance(data, list) else []) if not r.get("draft")]
        if not rels: raise CheckError("not_found")
        best = max(rels, key=lambda r: vkey(clean_tag(r.get("tag_name"))))
    else:
        best, cached = await get_json_cached(net, f"{base}/releases/latest")
        if not isinstance(best, dict) or not best.get("tag_name"): raise CheckError("bad_response")
    rel = release_from_api(best)
    if rel["package"] and not rel["package"]["sha256"] and rel["manifest_url"]:   # older assets without a digest: use latest.json
        try:
            r = await net.request("GET", rel["manifest_url"], retry=False)
            if r.status_code == 200:
                m = release_from_manifest(r.json(), f"{DEFAULT_WEB}/{owner}/{name}")
                if m["package"] and m["package"]["name"] == rel["package"]["name"]: rel["package"]["sha256"] = m["package"]["sha256"]
                rel["min_version"] = m["min_version"]
        except Exception: pass
    return rel, "GitHub API" + (" (cached, unchanged)" if cached else "")

async def _manifest_at(net, url, repo_url):
    r = await net.request("GET", url, headers={"Accept": "application/json"})
    if r.status_code == 404: return None
    if r.status_code >= 400: return None
    try: return release_from_manifest(r.json(), repo_url)
    except CheckError: return None
    except Exception: return None

async def _via_fallback(net, owner, name, channel):
    web = f"{web_base()}/{owner}/{name}"
    repo_url = f"{DEFAULT_WEB}/{owner}/{name}"
    if channel == "beta":
        r = await net.request("GET", f"{web}/releases.atom", headers={"Accept": "application/atom+xml"})
        tags = re.findall(r"/releases/tag/([^\"<>?#]+)", r.text) if r.status_code == 200 else []
        if r.status_code == 404 or (r.status_code == 200 and not tags): raise CheckError("not_found")
        if r.status_code >= 400: raise CheckError("blocked", detail=f"HTTP {r.status_code}")
        tag = max(set(tags), key=lambda t: vkey(clean_tag(t)))
        base_dl = f"{web}/releases/download/{tag}"; src = "releases.atom + direct download URL (fallback)"
    else:
        m = await _manifest_at(net, f"{web}/releases/latest/download/latest.json", repo_url)
        if m: return m, "latest.json (fallback)"
        r = await net.request("GET", f"{web}/releases/latest", follow=False, headers={"Accept": "text/html"})
        loc = r.headers.get("location", "")
        if r.status_code == 404: raise CheckError("not_found")
        mt = re.search(r"/releases/tag/([^/?#]+)", loc)
        if not mt: raise CheckError("bad_response", detail=f"redirect {r.status_code} {loc[:80]}")
        tag = mt.group(1); base_dl = f"{web}/releases/latest/download"; src = "releases/latest redirect + direct download URL (fallback)"
    if channel == "beta":
        m = await _manifest_at(net, f"{base_dl}/latest.json", repo_url)
        if m: return m, "latest.json (fallback)"
    ver = clean_tag(tag)
    pkg = None
    for nm in (f"jiv-{ver}-all-in-one.jivupdate", f"jiv-{ver}.jivupdate"):
        ok, size = await net.probe(f"{base_dl}/{nm}")
        if ok: pkg = {"name": nm, "url": f"{base_dl}/{nm}", "size": size, "sha256": ""}; break
    ok, size = await net.probe(f"{base_dl}/JivSetup.exe")
    inst = {"name": "JivSetup.exe", "url": f"{base_dl}/JivSetup.exe", "size": size, "sha256": ""} if ok else None
    return {"tag": tag, "version": ver, "prerelease": is_prerelease(ver), "notes": "", "url": f"{repo_url}/releases/tag/{tag}", "published": "",
            "package": pkg, "installer": inst, "min_version": "", "manifest_url": "", "notes_missing": True}, src

async def find_release(repo, channel="stable", proxy=""):
    """Newest release for the channel, normalised. Raises CheckError.  Result has 'source', 'warning' (when a fallback was used)."""
    try: owner, name = parse_repo(repo)
    except ValueError as e: raise CheckError("not_found", str(e))
    channel = "beta" if channel == "beta" else "stable"
    net = Net(proxy)
    try:
        warning = ""
        try:
            if _RATE["remaining"] == 0 and _RATE["reset"] > time.time() and "JIV_GITHUB_API" not in os.environ:
                raise CheckError("rate_limited", f"GitHub's rate limit for this network was reached. It resets at {_fmt_time(_RATE['reset'])}.", reset=_RATE["reset"])
            rel, source = await _via_api(net, owner, name, channel)
        except CheckError as e:
            if e.kind == "not_found": raise
            try:
                rel, source = await _via_fallback(net, owner, name, channel)
            except CheckError as e2:
                if e2.kind == "not_found" and e.kind in ("rate_limited", "blocked", "server"): raise e2
                e.detail = (e.detail + " | fallback: " + e2.message).strip(" |")
                raise e
            except Exception as e2:
                e.detail = (e.detail + " | fallback failed: " + str(e2)[:100]).strip(" |"); raise e
            warning = {"rate_limited": "The GitHub API is rate-limited for this network", "blocked": "The GitHub API is blocked",
                       "server": "The GitHub API is having problems", "timeout": "The GitHub API timed out",
                       "offline": "The GitHub API couldn't be reached", "ssl": "The GitHub API connection failed",
                       "proxy": "The proxy failed for the GitHub API"}.get(e.kind, "The GitHub API failed") + " – used the github.com fallback instead."
        rel.update(source=source, warning=warning, repo=f"{owner}/{name}", channel=channel, retries=net.retries_used,
                   via_fallback=bool(warning), system_ca=net.system_ca)
        return rel
    except CheckError: raise
    except Exception as e: raise classify(e)
    finally: await net.aclose()

# ---------------------------------------------------------------- download (resume + retry + sha256)
async def download(url, dest, size=0, sha256="", on_progress=None, proxy="", max_bytes=MAX_PACKAGE, attempts=None):
    """Download to dest (via dest.part), resuming with Range after a drop. Verifies size and sha256 when known.
    Raises CheckError. Returns dest."""
    dest = Path(dest); dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    net = Net(proxy, attempts=attempts or 5)
    t0 = time.time(); start_bytes = 0; last_err = None
    try:
        for i in range(net.attempts):
            have = part.stat().st_size if part.exists() else 0
            h = {"Accept": "application/octet-stream"}
            if have: h["Range"] = f"bytes={have}-"
            try:
                async with net.client().stream("GET", url, headers=h) as r:
                    if r.status_code == 416 and have and (not size or have >= size): break          # already complete
                    if r.status_code >= 400:
                        if r.status_code in (500, 502, 503, 504): raise CheckError("server", detail=f"HTTP {r.status_code}")
                        if r.status_code == 404: raise CheckError("not_found", "The update file is no longer available on GitHub (HTTP 404).")
                        raise CheckError("blocked", detail=f"HTTP {r.status_code}")
                    if r.status_code == 206 and have: mode = "ab"
                    else: mode = "wb"; have = 0                                                      # server ignored Range: restart
                    total = have + int(r.headers.get("content-length", 0) or 0) if r.headers.get("content-length") else size
                    if (total or size) and (total or size) > max_bytes: raise CheckError("bad_response", "The update file is larger than allowed.")
                    start_bytes = have; done = have
                    try:
                        with open(part, mode) as f:
                            async for chunk in r.aiter_bytes(65536):
                                f.write(chunk); done += len(chunk)
                                if done > max_bytes: raise CheckError("bad_response", "The update file is larger than allowed.")
                                if on_progress:
                                    el = max(time.time() - t0, 0.001)
                                    on_progress(done, total or size, (done - start_bytes) / el)
                    except OSError as e: raise CheckError("disk", detail=str(e))
                    last_err = None; break
            except CheckError as e:
                if e.kind in ("not_found", "blocked", "disk", "bad_response", "ssl", "proxy"): raise
                last_err = e
            except httpx.HTTPError as e:
                last_err = classify(e)
                if last_err.kind == "ssl" and not net.system_ca: net.system_ca = True; await net.aclose(); continue
                if last_err.kind in ("ssl", "proxy"): raise last_err
            if i < net.attempts - 1: await net.sleep(i)
        if last_err: raise last_err
        got = part.stat().st_size if part.exists() else 0
        if size and got != size:
            part.unlink(missing_ok=True); raise CheckError("integrity", f"Downloaded {got} bytes but expected {size}. The file was discarded.")
        if sha256:
            h = hashlib.sha256()
            with open(part, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
            if h.hexdigest() != sha256.lower():
                part.unlink(missing_ok=True); raise CheckError("integrity", "The download's SHA-256 checksum did not match the published one. The file was discarded.")
        os.replace(part, dest)
        if on_progress: on_progress(got, got, 0)
        return dest
    except CheckError: raise
    except Exception as e: raise classify(e)
    finally: await net.aclose()
