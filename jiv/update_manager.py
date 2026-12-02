"""Jiv 1.8.1 update manager: automatic background checks, status for the UI, skip-version, background download with
progress/resume, signature + sha256 verification. The UI polls /api/updates/status; nothing here blocks the app."""
import asyncio, json, os, re, time
from pathlib import Path
from . import __version__, releases as R, updater as UP
from .config import data_dir

INTERVALS = (1, 3, 6, 12, 24, 72, 168)   # hours offered in the UI (any value 1..168 is accepted)

def _now(): return time.time()

class UpdateManager:
    def __init__(self, cfg, apply_cb=None, auto_hook=None, audit=None):
        self.cfg, self.apply_cb, self.auto_hook, self.audit = cfg, apply_cb, auto_hook, audit
        self.rel = None; self.checking = False; self.fails = 0
        self.last_checked = 0; self.last_attempt = 0; self.last_error = None; self.last_ok = False
        self.dl = {"state": "idle"}; self._task = None; self._lock = None; self._first = True
        self._load()

    # ---------- persistence (badge survives a restart) ----------
    def _file(self): p = data_dir() / "updates"; p.mkdir(parents=True, exist_ok=True); return p / "check-state.json"
    def _load(self):
        try:
            s = json.loads(self._file().read_text("utf-8"))
            self.rel, self.last_checked, self.last_attempt = s.get("rel"), s.get("last_checked", 0), s.get("last_attempt", 0)
            self.last_error, self.fails = s.get("last_error"), s.get("fails", 0)
        except Exception: pass
    def _save(self):
        try:
            self._file().write_text(json.dumps({"rel": self.rel, "last_checked": self.last_checked, "last_attempt": self.last_attempt,
                                                "last_error": self.last_error, "fails": self.fails}), "utf-8")
        except Exception: pass

    # ---------- settings ----------
    def interval_secs(self):
        if os.environ.get("JIV_UPDATE_INTERVAL"): return float(os.environ["JIV_UPDATE_INTERVAL"])
        try: h = float(self.cfg.get("update_check_hours", 6))
        except (TypeError, ValueError): h = 6
        return max(1, min(168, h)) * 3600
    def auto_on(self): return bool(self.cfg.get("update_auto_check", True))
    def channel(self): return "beta" if self.cfg.get("update_channel") == "beta" else "stable"
    def repo(self): return UP.effective_repo(self.cfg.get("update_repo"))
    def retry_delay(self):
        """After failures retry sooner than the normal interval: 10, 20, 40 … minutes, never later than the interval."""
        return min(self.interval_secs(), 600 * (2 ** max(0, min(self.fails, 6) - 1)))
    def next_check(self):
        if not self.auto_on(): return 0
        return (self.last_attempt or _now()) + (self.retry_delay() if self.fails else self.interval_secs())

    # ---------- checking ----------
    def _lock_(self):
        if self._lock is None: self._lock = asyncio.Lock()
        return self._lock

    async def check(self, manual=False):
        async with self._lock_():
            self.checking = True; self.last_attempt = _now(); self.last_ok = False
            try:
                rel = await R.find_release(self.repo(), self.channel(), self.cfg.get("update_proxy") or "")
                self.rel = rel; self.last_checked = _now(); self.last_error = None; self.fails = 0; self.last_ok = True
            except R.CheckError as e:
                self.fails += 1
                self.last_error = {"kind": e.kind, "message": e.message, "detail": e.detail, "time": _now(), "manual": manual,
                                   "reset": e.reset or 0, "hint": R.HINTS.get(e.kind, "")}
                if e.kind == "not_found": self.rel = None; self.fails = 0
            except Exception as e:
                self.fails += 1
                self.last_error = {"kind": "network", "message": f"Update check failed: {type(e).__name__}: {str(e)[:150]}", "time": _now(), "manual": manual, "detail": "", "reset": 0, "hint": ""}
            finally:
                self.checking = False; self._save()
        return self.public()

    # ---------- skip ----------
    def skip(self, version):
        self.cfg.update({"update_skipped_version": (version or "").strip()})

    # ---------- view ----------
    def public(self):
        rel = self.rel or {}; latest = rel.get("version") or ""
        stable_only = self.channel() == "stable"
        available = bool(latest) and UP.vtuple(latest) > UP.vtuple(__version__) and not (stable_only and rel.get("prerelease"))
        skipped = available and (self.cfg.get("update_skipped_version") or "") == latest
        pkg, inst = rel.get("package"), rel.get("installer")
        min_v = rel.get("min_version") or ""
        needs_installer = available and (not pkg or (min_v and UP.vtuple(__version__) < UP.vtuple(min_v)) or self.dl.get("needs_installer") == latest)
        interval = self.interval_secs()
        stale = self.auto_on() and self.last_checked and _now() - self.last_checked > max(interval * 3, 24 * 3600) and bool(self.last_error)
        dl = dict(self.dl)
        return {"current": __version__, "latest": latest, "available": available, "skipped": skipped, "notify": available and not skipped,
                "notes": rel.get("notes", ""), "notes_missing": bool(rel.get("notes_missing")), "url": rel.get("url", ""), "prerelease": bool(rel.get("prerelease")),
                "published": rel.get("published", ""), "package": pkg, "installer": inst, "needs_installer": bool(needs_installer), "min_version": min_v,
                "channel": self.channel(), "repo": self.repo(), "source": rel.get("source", ""), "warning": rel.get("warning", ""), "via_fallback": bool(rel.get("via_fallback")),
                "checking": self.checking, "last_ok": self.last_ok, "last_checked": self.last_checked, "last_attempt": self.last_attempt, "last_error": self.last_error,
                "stale": bool(stale), "next_check": self.next_check(), "auto_check": self.auto_on(), "interval_hours": round(interval / 3600, 2),
                "download": dl, "rate": R.rate_info(), "notify_desktop": bool(self.cfg.get("update_notify_desktop")),
                "skipped_version": self.cfg.get("update_skipped_version") or "", "proxy": self.cfg.get("update_proxy") or "",
                "status": "checking" if self.checking else dl.get("state") if dl.get("state") in ("downloading", "installing") else
                          "available" if available else "error" if self.last_error and not rel else "uptodate" if rel else "unknown"}

    # ---------- download ----------
    def _prog(self, done, total, speed):
        self.dl.update(done=done, total=total, pct=round(100 * done / total, 1) if total else 0, speed=int(speed))

    async def run_download(self, kind="package", then_apply=False, item=None):
        """Download + verify. kind='package' (.jivupdate → staged) or 'installer' (JivSetup.exe). Awaitable; also run as a task."""
        rel = self.rel or {}; item = item or rel.get(kind)
        if not item:
            self.dl = {"state": "error", "kind": kind, "message": f"This release has no {'update package' if kind == 'package' else 'installer'}."}; return self.dl
        ver = rel.get("version")
        self.dl = {"state": "downloading", "kind": kind, "version": ver, "name": item["name"], "done": 0, "total": item.get("size", 0), "pct": 0, "speed": 0,
                   "started": _now(), "sha256_known": bool(item.get("sha256"))}
        folder = data_dir() / "updates" / ("installers" if kind == "installer" else "downloads")
        dest = folder / re.sub(r"[^A-Za-z0-9._-]", "_", item["name"])
        try:
            await R.download(item["url"], dest, item.get("size", 0), item.get("sha256", ""), on_progress=self._prog, proxy=self.cfg.get("update_proxy") or "",
                             max_bytes=R.MAX_INSTALLER if kind == "installer" else R.MAX_PACKAGE)
            if kind == "installer":
                if dest.read_bytes()[:2] != b"MZ":
                    dest.unlink(missing_ok=True); raise R.CheckError("integrity", "The downloaded installer is not a Windows program, so it was thrown away.")
                self.dl.update(state="ready", path=str(dest), pct=100); return self.dl
            meta = UP.stage_file(dest, origin="github", extra={"release": ver, "asset": item["name"]})
            dest.unlink(missing_ok=True)
            if not meta.get("ok"):
                err = meta.get("error", "verification failed")
                try: UP.discard(meta["id"])
                except Exception: pass
                bad_sig = "signature" in err.lower() or "hash mismatch" in err.lower() or "tampered" in err.lower()
                needs = "needs jiv" in err.lower()
                self.dl.update(state="error", rejected=bad_sig, needs_installer=ver if needs else "", message=(
                    "REJECTED: " + err + " – the file was not installed." if bad_sig else
                    err + (" Use the full installer instead." if needs else "")))
                if self.audit: self.audit("update-check", "update_rejected", {"version": ver, "reason": err[:200]}, "denied")
                return self.dl
            self.dl.update(state="ready", staged_id=meta["id"], signed=bool(meta.get("signed")), label=meta.get("label", ""), pct=100)
            if then_apply and meta.get("signed") and self.apply_cb:
                self.dl["state"] = "installing"
                res = await self.apply_cb(meta["id"]); self.dl["apply"] = res
                self.dl["state"] = "installing" if res.get("restarting") else "installed"
            elif then_apply:
                self.dl["message"] = "This package is not signed by the Jiv key, so it needs your review on the Updates page."
            return self.dl
        except UP.UpdateError as e:
            self.dl.update(state="error", kind=kind, message=str(e)[:400], error_kind="apply", retryable=False)
            return self.dl
        except R.CheckError as e:
            self.dl.update(state="error", kind=kind, message=e.message, error_kind=e.kind, detail=e.detail, retryable=e.kind in ("offline", "timeout", "server", "network"))
            return self.dl
        except Exception as e:
            self.dl.update(state="error", kind=kind, message=f"{type(e).__name__}: {str(e)[:200]}", error_kind="network", retryable=True)
            return self.dl

    def start_download(self, kind="package", then_apply=False):
        if self._task and not self._task.done(): return self.dl
        self._task = asyncio.create_task(self.run_download(kind, then_apply))
        return self.dl

    def busy(self): return bool(self._task and not self._task.done())

    # ---------- background loop ----------
    async def loop(self):
        await asyncio.sleep(float(os.environ.get("JIV_UPDATE_FIRST_CHECK", 6)))   # a few seconds after launch – never blocks startup
        while True:
            try:
                due = self._first or _now() >= self.next_check()
                if self.auto_on() and due:
                    self._first = False
                    await self.check(manual=False)
                    if self.auto_hook: await self.auto_hook(self)
                elif self._first: self._first = False
            except asyncio.CancelledError: raise
            except Exception as e:
                self.last_error = {"kind": "network", "message": f"Automatic check failed: {str(e)[:150]}", "time": _now(), "detail": "", "reset": 0, "hint": ""}
            await asyncio.sleep(min(20.0, max(1.0, self.interval_secs() / 4)))
