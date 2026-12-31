import asyncio, json, uuid, re
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from .config import Config, PROVIDERS, SESSION_TOKEN, data_dir
from .db import DB
from .agent import Permissions, Runner
from . import providers as P, tools as T
from . import colibri as COLI
from . import fastpath as FP, intent as INT, cmdgen as CG, refusal_ux as RU
from .providers import ProviderError
from . import hardware as HW, models_catalog as MC, ollama_mgr as OM

STATIC = Path(__file__).parent / "static"
cfg = Config(); db = DB(); perms = Permissions(cfg, db); runner = Runner(cfg, db, perms)
from .learning import Learning, auto_extract
from . import languages as LANG
learn = Learning(db); runner.learn = learn
from . import batch as BT
from . import builder as BD
batch = BT.BatchManager(db, cfg); runner.batch = batch
try:
    from . import devices as _DV
    COLI.GPU_ENV = _DV.apply_env_for_start(cfg.data, "colibri")   # 1.10.0: saved GPU choice for a Colibri that Jiv starts
except Exception: pass
from . import agent as _AG; _AG.BATCH_MGR["m"] = batch
from . import setup_center as SC, comfy as CM, media_safety as MS, faceswap as FS
from . import model_finder as MF, devices as DV
from . import drives as DR, drive_routes as DRT, voice as VO
setup_jobs = SC.SetupJobs(); media = CM.MediaManager(cfg, db); _AG.MEDIA_MGR["m"] = media
faceswap_mgr = FS.FaceSwapManager(media, db, cfg)
RUNS: dict = {}
RUN_CONV: dict = {}   # run id -> {"conv": conversation id}
app = FastAPI(title="Jiv Desktop", docs_url=None, redoc_url=None, openapi_url=None)

ALLOWED_HOSTS = {"127.0.0.1", "localhost"}

@app.middleware("http")
async def guard(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]")
    if host not in ALLOWED_HOSTS:                      # DNS-rebinding protection
        return JSONResponse({"error": "bad host"}, 403)
    origin = request.headers.get("origin")
    if origin and origin != "null":
        oh = origin.split("://", 1)[-1].rsplit(":", 1)[0]
        if oh not in ALLOWED_HOSTS: return JSONResponse({"error": "bad origin"}, 403)
    tok = request.headers.get("x-jiv-token")
    if not tok and request.method == "GET" and request.url.path.startswith("/api/uploads/") and request.url.path.endswith("/raw"):
        tok = request.query_params.get("t")  # <img> previews can't send headers
    if not tok and request.method == "GET" and request.url.path.startswith("/api/batch/jobs/") and "/download/" in request.url.path:
        tok = request.query_params.get("t")  # download links
    if not tok and request.method == "GET" and request.url.path.startswith("/api/builder/projects/") and "/download/" in request.url.path:
        tok = request.query_params.get("t")
    if not tok and request.method == "GET" and (request.url.path.startswith("/api/media/file/") or request.url.path.startswith("/api/faceswap/input/")):
        tok = request.query_params.get("t")
    if request.url.path.startswith("/api/") and tok != SESSION_TOKEN:
        return JSONResponse({"error": "missing or invalid session token"}, 403)
    resp = await call_next(request)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: https:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'"
    return resp

@app.get("/", response_class=HTMLResponse)
async def index():
    from . import __version__ as _v
    return (STATIC / "index.html").read_text("utf-8").replace("__JIV_TOKEN__", SESSION_TOKEN).replace("__JIV_VERSION__", _v)

app.mount("/static", StaticFiles(directory=STATIC), name="static")

def state():
    from . import __version__ as _v
    return {"version": _v, "config": cfg.public(), "providers": PROVIDERS, "agents": db.agents(), "conversations": db.convs(),
            "tools": [{"name": n, "changes": T.needs_permission(n)} for n in T.all_tool_names()],
            "data_dir": str(data_dir())}

@app.get("/api/state")
async def get_state(): return state()

@app.post("/api/settings")
async def settings(req: Request):
    d = await req.json()
    if str(d.get("api_key", "")).startswith("••••"): d.pop("api_key")
    if d.get("provider") == "colibri" and not str(d.get("api_key") or "").strip() and cfg.get("colibri_key"):
        d["api_key"] = cfg.get("colibri_key")   # 1.10.0: picking Colibri in the provider list keeps its saved key
    for k in [k for k in d if str(k).startswith("trade_")]: d.pop(k)   # trading settings go through /api/trade/settings
    for k in ("install_drive_memory", "ollama_models_dir", "ollama_program_dir", "media_install_dirs"):
        d.pop(k, None)
    for k in [k for k in d if str(k).startswith("adult_")]: d.pop(k)   # 1.9.0: adult mode changes only through /api/adult/enable (18+ confirmation) and /api/adult/disable
    if d.get("answer_length") not in (None, "auto", "short", "normal", "detailed"): d.pop("answer_length")
    if d.get("verify_mode") not in (None, "off", "auto", "always"): d.pop("verify_mode")
    if d.get("plan_mode") not in (None, "auto", "on", "off"): d.pop("plan_mode")
    if "context_budget_chars" in d: d["context_budget_chars"] = max(0, min(200000, int(float(d["context_budget_chars"] or 0))))
    if "max_tokens" in d: d["max_tokens"] = max(0, min(32768, int(float(d["max_tokens"] or 0))))
    if "temperature" in d: d["temperature"] = max(0.0, min(2.0, float(d["temperature"])))
    for k in [k for k in d if str(k).startswith("colibri_")]:   # 1.10.0: Colibri settings change only through /api/colibri/*
        d.pop(k)
    if "model" in d and not str(d.get("model") or "").strip(): d.pop("model")   # never wipe the model with an empty pick
    if d.get("think_mode") not in (None, "off", "auto", "on"): d.pop("think_mode")
    if "icon_style" in d and d.get("icon_style") not in ("3d", "line"): d.pop("icon_style")
    if "theme" in d and d.get("theme") not in ("ivory", "jarvis", "dark", "light"): d.pop("theme")
    if "glow_intensity" in d and d.get("glow_intensity") not in ("low", "medium", "high"): d.pop("glow_intensity")
    if "ivory_notice_pending" in d: d["ivory_notice_pending"] = bool(d["ivory_notice_pending"])
    if "form_of_address" in d: d["form_of_address"] = str(d.get("form_of_address") or "").strip()[:40]
    if "open_in" in d and d.get("open_in") not in ("window", "browser"): d.pop("open_in")
    if "fallback_models" in d:
        fm = d["fallback_models"]; fm = fm.split(",") if isinstance(fm, str) else fm
        d["fallback_models"] = [str(x).strip() for x in (fm or []) if str(x).strip() and not any(ch in str(x) for ch in " \"\n;&|")][:5]
    if "stall_timeout" in d: d["stall_timeout"] = max(20, min(900, int(float(d["stall_timeout"] or 180))))
    if "searx_url" in d:
        su = str(d.get("searx_url") or "").strip()
        if su and not (su.startswith("http://") or su.startswith("https://")): d["searx_url"] = ""
        else: d["searx_url"] = su.rstrip("/")
    if "search_cache_ttl" in d: d["search_cache_ttl"] = max(0, min(86400, int(float(d["search_cache_ttl"] or 3600))))
    cfg.update(d); return cfg.public()

@app.get("/api/desktop/status")
async def desktop_status():
    """1.18.1: whether this launch is the app window or the browser, and why the window was not used."""
    from . import desktop
    return desktop.public_status()

@app.post("/api/desktop/retry-window")
async def desktop_retry_window():
    """Restart Jiv in its own app window (the 'Retry in app window' button)."""
    from . import desktop
    if not os.environ.get("JIV_LAUNCH") and not os.environ.get("JIV_PORT"):
        raise HTTPException(400, "This Jiv was not started by its launcher, so it cannot restart itself.")
    desktop.request_retry_window()
    return {"ok": True, "message": "Restarting Jiv in the app window..."}

@app.post("/api/desktop/install-webview2")
async def desktop_install_webview2():
    """Download and silently install the Microsoft Edge WebView2 Runtime, then restart in the app window."""
    from . import desktop
    ok = await asyncio.get_running_loop().run_in_executor(None, desktop.install_webview2)
    desktop.log(f"WebView2 install requested from the banner: {'installed' if ok else 'failed'}")
    if ok:
        desktop.request_retry_window()
        return {"ok": True, "installed": True, "message": "WebView2 is installed. Restarting Jiv in the app window..."}
    return {"ok": False, "installed": False, "message": "WebView2 could not be installed. Check the internet connection, or install the Evergreen WebView2 Runtime from Microsoft, then click Retry in app window."}

@app.get("/api/fallback")
async def fallback_status():
    """Which INSTALLED model would answer if the selected one fails technically (read-only; never downloads)."""
    from . import reliability as REL
    from urllib.parse import urlparse
    base, ourl, model = cfg.get("base_url") or "", OURL(), cfg.get("model") or ""
    out = {"enabled": bool(cfg.get("fallback_enabled", True)), "preferred": cfg.get("fallback_models") or [], "primary": model,
           "same_server": urlparse(base).netloc == urlparse(ourl).netloc, "installed": [], "effective": None}
    try: out["installed"] = await REL.installed_models(ourl)
    except Exception as e: out["error"] = str(e)[:200]; return out
    if out["same_server"]:
        out["effective"] = REL.choose_fallback(out["installed"], model, out["preferred"], float(cfg.get("fallback_max_gb", 3.5) or 3.5))
    return out

@app.get("/api/connection")
async def connection():
    """Is the model server reachable? Used by the reconnect banner."""
    base = cfg.get("base_url") or ""; model = cfg.get("model") or ""
    out = {"base_url": base, "model": model, "is_ollama": "11434" in base or cfg.get("provider") == "ollama"}
    if not base: return {**out, "ok": False, "error": "No model server configured."}
    try:
        ms = await P.list_models(base, cfg.get("api_key", ""), timeout=3.0)
        return {**out, "ok": True, "model_listed": (not model) or model in ms or any(m.split(":")[0] == model.split(":")[0] and model.endswith(":latest") for m in ms), "count": len(ms)}
    except Exception as e:
        return {**out, "ok": False, "error": f"{type(e).__name__}: {e}"[:200]}

async def _conn(d):
    key = d.get("api_key") or ""
    if not key or key.startswith("••••"): key = cfg.get("api_key", "")
    return (d.get("base_url") or cfg.get("base_url")), key

@app.post("/api/models")
async def models(req: Request):
    base, key = await _conn(await req.json())
    try: return {"ok": True, "models": await P.list_models(base, key)}
    except Exception as e: return {"ok": False, "error": str(e)[:300], "models": []}

@app.post("/api/test")
async def test(req: Request):
    d = await req.json(); base, key = await _conn(d); model = d.get("model") or cfg.get("model")
    try:
        out = ""
        async for k, v in P.stream_chat(base, key, model, [{"role": "user", "content": "Reply with just: OK"}], 0):
            if k == "text": out += v
        return {"ok": True, "reply": out[:200]}
    except Exception as e: return {"ok": False, "error": str(e)[:400]}

@app.get("/api/autodetect")
async def autodetect(): return {"found": await P.autodetect()}

# agents
@app.post("/api/agents")
async def new_agent(req: Request):
    d = await req.json()
    if not d.get("name"): raise HTTPException(400, "name required")
    if db.agent_by_name(d["name"]): raise HTTPException(400, "name exists")
    return db.create_agent(d["name"], d.get("persona") or "You are {name}, a helpful assistant.", d.get("model", ""), d.get("tools") or ["*"])

@app.put("/api/agents/{aid}")
async def edit_agent(aid: str, req: Request):
    d = await req.json(); return db.update_agent(aid, **{k: d.get(k) for k in ("name", "persona", "model", "tools", "memory")})

@app.delete("/api/agents/{aid}")
async def del_agent(aid: str):
    a = db.agent(aid)
    if a and a["is_main"]: raise HTTPException(400, "The main agent can be renamed but not deleted.")
    db.delete_agent(aid); return {"ok": True}

# conversations
@app.get("/api/conversations/{cid}")
async def get_conv(cid: str): return {"conversation": db.conv(cid), "messages": db.msgs(cid), "ratings": learn.ratings(cid)}

# ---------- learning: memory, skills, feedback ----------
@app.get("/api/memory")
async def memory_list(): return {"memories": learn.memories(), "auto_memory": cfg.get("auto_memory", True)}
@app.post("/api/memory")
async def memory_add(req: Request):
    d = await req.json(); mid = learn.add(d.get("text", ""), d.get("kind", "fact"), "user")
    if not mid: raise HTTPException(400, "empty memory")
    return {"id": mid}
@app.post("/api/memory/merge")
async def memory_merge(): return {"merged": learn.merge_duplicates()}
@app.put("/api/memory/{mid}")
async def memory_edit(mid: int, req: Request):
    d = await req.json(); learn.update(mid, d.get("text"), d.get("kind")); return {"ok": True}
@app.delete("/api/memory/{mid}")
async def memory_del(mid: int): learn.delete(mid); return {"ok": True}
@app.post("/api/memory/settings")
async def memory_settings(req: Request):
    d = await req.json(); cfg.update({"auto_memory": bool(d.get("auto_memory"))}); return {"ok": True}

@app.get("/api/skills")
async def skills_list(): return {"skills": learn.skills()}
@app.post("/api/skills")
async def skills_save(req: Request):
    d = await req.json()
    try: sk = learn.save_skill(d.get("name"), d.get("description", ""), d.get("steps", ""), d.get("language", ""), d.get("script", ""))
    except ValueError as e: raise HTTPException(400, str(e))
    db.audit("user", "save_skill", {"name": sk["name"]}, "allowed"); return sk
@app.put("/api/skills/{sid}")
async def skills_edit(sid: int, req: Request):
    learn.update_skill(sid, **(await req.json())); return {"ok": True}
@app.delete("/api/skills/{sid}")
async def skills_del(sid: int): learn.delete_skill(sid); return {"ok": True}

@app.post("/api/feedback")
async def feedback(req: Request):
    d = await req.json(); cid, mid = d.get("conv_id"), int(d.get("msg_id") or 0)
    msgs = db.msgs(cid or ""); ans = next((m for m in msgs if m["id"] == mid), None)
    if not ans: raise HTTPException(404, "message not found")
    question = next((m["content"] for m in reversed(msgs) if m["id"] < mid and m["role"] == "user"), "")
    return learn.feedback(cid, mid, d.get("rating", 1), d.get("correction", ""), question, ans["content"])

# ---------- languages ----------
@app.get("/api/languages")
async def languages(force: int = 0):
    return {"runtimes": await asyncio.to_thread(LANG.detect, bool(force)), "workspace": str(LANG.workspace()),
            "installer": "winget" if (LANG.IS_WIN or os.environ.get("JIV_WINGET")) else "brew" if LANG.IS_MAC else "",
            "installer_found": bool(LANG.winget_exe()) if (LANG.IS_WIN or os.environ.get("JIV_WINGET")) else bool(__import__("shutil").which("brew")) if LANG.IS_MAC else False}
@app.post("/api/languages/install")
async def languages_install(req: Request):
    d = await req.json(); lid = d.get("id")
    if lid not in LANG.RUNTIMES: raise HTTPException(400, "unknown language")
    if d.get("approved") is not True:
        db.audit("user", "install_language", {"id": lid}, "denied"); raise HTTPException(400, "This needs your permission first.")
    try:
        choice = DRT.take(d, DRT.LANG)
    except DR.DriveError as e:
        return DRT.refuse(e)
    try: jid = await LANG.install(lid, location=str(Path(choice["folder"]) / lid))
    except ValueError as e: raise HTTPException(400, str(e))
    db.audit("user", "install_language", {"id": lid, "cmd": LANG.install_cmd(lid)}, "allowed")
    return {"job": jid}
@app.get("/api/languages/jobs/{jid}")
async def languages_job(jid: str):
    j = LANG.job_view(jid)
    if not j: raise HTTPException(404, "no such job")
    return j

@app.put("/api/conversations/{cid}")
async def ren_conv(cid: str, req: Request): db.rename_conv(cid, (await req.json())["title"]); return {"ok": True}

@app.delete("/api/conversations/{cid}")
async def del_conv(cid: str):
    db.delete_conv(cid)
    try: stories.delete(cid)
    except Exception: pass
    return {"ok": True}

@app.get("/api/audit")
async def audit(): return db.audit_log()

@app.post("/api/permission/{pid}")
async def permission(pid: str, req: Request):
    d = (await req.json()).get("decision")
    if d not in ("once", "always", "deny"): raise HTTPException(400, "bad decision")
    return {"ok": perms.resolve(pid, d)}

@app.post("/api/stop/{rid}")
async def stop(rid: str):
    t = RUNS.get(rid)
    if t: t.cancel()
    return {"ok": bool(t)}

# ---------- chat attachments ----------
from . import uploads as UPL

@app.post("/api/uploads")
async def upload_file(req: Request):
    body = await req.body()
    if not body: raise HTTPException(400, "empty file")
    if len(body) > UPL.MAX_UPLOAD: raise HTTPException(413, "File too large (max 50 MB).")
    from urllib.parse import unquote as _uq
    try: meta = await asyncio.to_thread(UPL.save, _uq(req.headers.get("X-Filename") or "file"), body)
    except ValueError as e: raise HTTPException(400, str(e))
    _base, _key, model = runner.conn(db.main_agent())
    meta["vision"] = UPL.is_vision_model(model)
    return meta

@app.post("/api/uploads/{uid}/unlock")
async def upload_unlock(uid: str, req: Request):
    d = await req.json()
    pwd = str(d.get("password") or "")
    if not pwd: raise HTTPException(400, "Password is required.")
    try: meta = await asyncio.to_thread(UPL.unlock, uid, pwd)
    except ValueError as e: raise HTTPException(400, str(e))
    _base, _key, model = runner.conn(db.main_agent())
    meta["vision"] = UPL.is_vision_model(model)
    return meta

@app.get("/api/uploads/{uid}/search")
async def upload_search(uid: str, q: str = "", top_k: int = 3):
    m = UPL.get(uid)
    if not m: raise HTTPException(404, "not found")
    hits = UPL.retrieve(m, q, top_k=max(1, min(8, int(top_k or 3))))
    return {"id": uid, "name": m["name"], "query": q, "chunks": hits, "total_chunks": m.get("chunk_count", 0)}

@app.get("/api/uploads/capabilities")
async def upload_capabilities():
    from . import file_reader as FR
    return {"ocr": FR.ocr_status(), "max_upload_bytes": FR.MAX_UPLOAD,
            "limits": {"max_files": FR.MAX_ARCHIVE_FILES, "max_uncompressed": FR.MAX_ARCHIVE_UNCOMPRESSED,
                       "max_ratio": FR.MAX_ARCHIVE_RATIO, "max_depth": FR.MAX_ARCHIVE_DEPTH}}

@app.post("/api/uploads/install-ocr")
async def upload_install_ocr(req: Request):
    '''Optional local OCR engine install (rapidocr-onnxruntime) gated by explicit approval + drive choice.'''
    d = await req.json()
    if not d.get("approved"):
        db.audit("user", "install_ocr", {}, "denied"); raise HTTPException(400, "Needs your approval first.")
    choice, err = _resolve_drive(d, "media", need_gb=0.4)
    if err: raise HTTPException(400, err)
    target_dir = Path(choice["folder"]) / "ocr_pkg"
    target_dir.mkdir(parents=True, exist_ok=True)
    db.audit("user", "install_ocr", {"dir": str(target_dir)}, "allowed")
    cmd = [UP.console_python(), "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
           "--prefer-binary", "--target", str(target_dir), "rapidocr-onnxruntime"]
    r = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise HTTPException(500, f"OCR install failed: {(r.stderr or r.stdout)[-300:]}")
    if str(target_dir) not in sys.path: sys.path.insert(0, str(target_dir))
    from . import file_reader as FR
    return {"ok": True, "dir": str(target_dir), "ocr": FR.ocr_status()}

@app.get("/api/uploads/{uid}/raw")
async def upload_raw(uid: str):
    from fastapi.responses import FileResponse
    m = UPL.get(uid)
    if not m: raise HTTPException(404, "not found")
    if m["kind"] == "image":  # previews only; other files are never rendered by the browser
        return FileResponse(UPL.file_path(m), media_type=m["mime"], headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})
    return FileResponse(UPL.file_path(m), media_type="application/octet-stream", filename=m["name"], headers={"X-Content-Type-Options": "nosniff"})

@app.post("/api/chat")
async def chat(req: Request):
    d = await req.json()
    agent = db.agent(d.get("agent_id") or "") or db.main_agent()
    msg = (d.get("message") or "").strip()
    atts = [m for m in (UPL.get(x) for x in (d.get("attachments") or [])[:10]) if m]
    mode = "regenerate" if d.get("regenerate") else "edit" if d.get("edit") else "new"
    conv = db.conv(d.get("conv_id") or "")
    if mode != "new":
        if not conv: raise HTTPException(400, "nothing to " + mode)
        if any(r["conv"] == conv["id"] for r in RUN_CONV.values()): raise HTTPException(409, "Wait for the current answer to finish (or press Stop).")
        ms = db.msgs(conv["id"]); lu = next((m for m in reversed(ms) if m["role"] == "user"), None)
        if not lu: raise HTTPException(400, "no message to " + mode)
        if mode == "regenerate":
            db.delete_msgs_from(conv["id"], lu["id"] + 1); msg = lu["content"]
        else:
            if not msg: raise HTTPException(400, "empty message")
            atts = [m for m in (UPL.get(x["id"]) for x in (lu["meta"] or {}).get("attachments") or []) if m]
            db.delete_msgs_from(conv["id"], lu["id"])
    if not msg and atts: msg = "(see attached file" + ("s" if len(atts) > 1 else "") + ")"
    if not msg: raise HTTPException(400, "empty message")
    if not conv:
        conv = db.create_conv(agent["id"], msg[:48] + ("…" if len(msg) > 48 else ""))
    else:
        agent = db.agent(conv["agent_id"]) or agent
    if mode != "regenerate":
        db.add_msg(conv["id"], "user", msg, {"attachments": [{k: a.get(k) for k in ("id", "name", "kind", "size", "mime", "chars", "error")} for a in atts]} if atts else None)
    q: asyncio.Queue = asyncio.Queue(); rid = uuid.uuid4().hex[:10]
    async def emit(ev): await q.put(ev)
    if cfg.get("auto_memory", True) and mode != "regenerate":
        for kind, fact in auto_extract(msg):
            mid = learn.add(fact, kind, "auto")
            if mid: await q.put({"type": "memory_saved", "text": fact, "id": mid, "auto": True})
    async def work():
        try:
            await emit({"type": "start", "run_id": rid, "conv_id": conv["id"], "agent": agent["name"], "mode": mode})
            await runner.run(agent, conv["id"], emit)
        except asyncio.CancelledError:
            part = ((runner.turn.get(conv["id"]) or {}).get("partial") or "").rstrip()
            db.add_msg(conv["id"], "assistant", (part + "\n\n" if part else "") + "_(stopped)_", {"agent": agent["name"], "stopped": True})
            await q.put({"type": "stopped", "kept": len(part)})
        except ProviderError as e: await q.put({"type": "error", "text": f"Model server error — {e}"})
        except Exception as e: await q.put({"type": "error", "text": f"{type(e).__name__}: {e}"})
        finally: await q.put(None); RUNS.pop(rid, None); RUN_CONV.pop(rid, None)
    RUN_CONV[rid] = {"conv": conv["id"]}
    RUNS[rid] = asyncio.create_task(work())
    async def gen():
        while True:
            ev = await q.get()
            if ev is None: yield "data: " + json.dumps({"type": "done", "conv_id": conv["id"]}) + "\n\n"; break
            yield "data: " + json.dumps(ev, default=str) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

# ---------------- batch jobs (1.4) ----------------
def _bt(fn, *a):
    try: return fn(*a)
    except (ValueError, KeyError, json.JSONDecodeError, UnicodeDecodeError) as e: raise HTTPException(400, str(e) or type(e).__name__)

@app.post("/api/batch/upload")
async def batch_upload(req: Request):
    from urllib.parse import unquote as _uq
    body = await req.body()
    if not body: raise HTTPException(400, "empty file")
    if len(body) > 200 * 1024 * 1024: raise HTTPException(413, "File too large (max 200 MB).")
    try: return await asyncio.to_thread(BT.save_input, req.headers.get("X-Set") or "", _uq(req.headers.get("X-Filename") or "file"), body)
    except Exception as e: raise HTTPException(400, f"Could not read that file: {e}")

@app.post("/api/batch/preview")
async def batch_preview(req: Request): return await asyncio.to_thread(_bt, batch.preview, await req.json())

@app.post("/api/batch/estimate")
async def batch_estimate(req: Request):
    try: return await batch.estimate(await req.json())
    except ValueError as e: raise HTTPException(400, str(e))
    except Exception as e: raise HTTPException(502, f"Test item failed: {e}")

@app.post("/api/batch/jobs")
async def batch_create(req: Request):
    d = await req.json()
    if d.get("approved") is not True: raise HTTPException(400, "Starting a batch job needs your permission first.")
    spec = d.get("spec") or {}
    j = await asyncio.to_thread(_bt, batch.create, spec, d.get("job_id"), d.get("name"), d.get("estimate"))
    db.audit("Batch", "start_batch", {"job": j["id"], "items": j["total"], "prompt": (j["spec"].get("prompt") or "")[:300], "output": j["output_dir"]}, "allowed")
    return j

@app.get("/api/batch/jobs")
async def batch_jobs(): return {"jobs": batch.jobs(), "busy": batch.busy()}

@app.get("/api/batch/jobs/{jid}")
async def batch_job(jid: str, log: int = 60):
    j = batch.job(jid, log=min(500, log))
    if not j: raise HTTPException(404, "no such job")
    return j

@app.get("/api/batch/jobs/{jid}/items")
async def batch_items(jid: str, status: str = "", offset: int = 0, limit: int = 50): return batch.items(jid, status or None, offset, min(500, limit))

@app.post("/api/batch/jobs/{jid}/{action}")
async def batch_action(jid: str, action: str):
    if action not in ("pause", "resume", "cancel"): raise HTTPException(404, "unknown action")
    ok = getattr(batch, action)(jid)
    if not ok: raise HTTPException(409, f"Can't {action} this job right now.")
    return batch.job(jid)

@app.delete("/api/batch/jobs/{jid}")
async def batch_delete(jid: str): batch.delete(jid); return {"ok": True}

@app.get("/api/batch/jobs/{jid}/download/{name}")
async def batch_download(jid: str, name: str, rebuild: int = 1):
    from fastapi.responses import FileResponse
    if not batch.job(jid): raise HTTPException(404, "no such job")
    if rebuild:
        try: await asyncio.to_thread(batch.build_outputs, jid)
        except Exception as e: raise HTTPException(500, f"Could not build the files: {e}")
    if name not in BT.output_files(jid): raise HTTPException(404, "file not found")
    return FileResponse(BT.job_dir(jid) / "output" / name, media_type="application/octet-stream", filename=name, headers={"X-Content-Type-Options": "nosniff"})

@app.get("/api/batch/templates")
async def batch_templates(): return {"templates": batch.templates()}
@app.post("/api/batch/templates")
async def batch_template_save(req: Request): return _bt(batch.save_template, await req.json())
@app.delete("/api/batch/templates/{tid}")
async def batch_template_del(tid: int): batch.delete_template(tid); return {"ok": True}


# ---------------- Builder (1.6.0, deterministic, no AI) ----------------
def _builder_ok(d, action, detail):
    if d.get("approved") is not True:
        raise HTTPException(400, "This action needs your permission first.")
    db.audit("Builder", action, detail, "allowed")

def _be(fn, *a, **k):
    try:
        return fn(*a, **k)
    except BD.BuilderError as e:
        raise HTTPException(400, str(e))

@app.get("/api/builder/templates")
async def builder_templates():
    return {"templates": [BD.public_tpl(t) for t in BD.list_templates()]}

@app.get("/api/builder/templates/{tid}")
async def builder_template(tid: str):
    return BD.public_tpl(_be(BD.get_template, tid))

@app.get("/api/builder/snippets")
async def builder_snippets():
    return {"snippets": BD.list_snippets()}

@app.get("/api/builder/tools")
async def builder_tools():
    return await asyncio.to_thread(BD.detect_tools)

@app.get("/api/builder/default-folder")
async def builder_default_folder(name: str = "project"):
    return {"folder": BD.default_folder(name)}

@app.get("/api/builder/projects")
async def builder_projects():
    return {"projects": BD.list_projects()}

@app.get("/api/builder/projects/{pid}")
async def builder_project(pid: str):
    return _be(BD.get_project, pid)

@app.delete("/api/builder/projects/{pid}")
async def builder_forget(pid: str):
    """Remove from the list only; does not delete files on disk."""
    _be(BD.forget_project, pid)
    return {"ok": True}

@app.post("/api/builder/preview")
async def builder_preview(req: Request):
    d = await req.json()
    return _be(BD.preview_files, d.get("template"), d.get("name"), d.get("options") or {}, d.get("folder"))

@app.post("/api/builder/generate")
async def builder_generate(req: Request):
    d = await req.json()
    prev = _be(BD.preview_files, d.get("template"), d.get("name"), d.get("options") or {}, d.get("folder"))
    _builder_ok(d, "builder_generate", {"template": d.get("template"), "folder": prev["folder"], "files": [f["path"] for f in prev["files"]]})
    return await asyncio.to_thread(lambda: _be(BD.generate, d.get("template"), d.get("name"), d.get("options") or {}, d.get("folder")))

@app.get("/api/builder/projects/{pid}/tree")
async def builder_tree(pid: str):
    return {"tree": _be(BD.tree, pid)}

@app.get("/api/builder/projects/{pid}/file")
async def builder_read(pid: str, path: str):
    text, mtime = _be(BD.read_file, pid, path)
    return {"path": path, "content": text, "mtime": mtime}

@app.post("/api/builder/projects/{pid}/file")
async def builder_write(pid: str, req: Request):
    d = await req.json()
    rel = d.get("path") or ""
    _builder_ok(d, "builder_write", {"project": pid, "path": rel})
    return _be(BD.write_file, pid, rel, d.get("content") or "")

@app.post("/api/builder/projects/{pid}/snippet")
async def builder_snippet(pid: str, req: Request):
    d = await req.json()
    _builder_ok(d, "builder_snippet", {"project": pid, "path": d.get("path"), "snippet": d.get("snippet")})
    return _be(BD.insert_snippet, pid, d.get("path") or "", d.get("snippet") or "")

@app.post("/api/builder/projects/{pid}/save-template")
async def builder_save_tpl(pid: str, req: Request):
    d = await req.json()
    _builder_ok(d, "builder_save_template", {"project": pid, "id": d.get("id") or d.get("name")})
    return _be(BD.save_as_template, pid, d.get("id") or "", d.get("name") or "", d.get("description") or "")

@app.post("/api/builder/projects/{pid}/build")
async def builder_build(pid: str, req: Request):
    d = await req.json()
    proj = _be(BD.get_project, pid)
    _builder_ok(d, "builder_build", {"project": pid, "folder": proj["folder"]})
    return _be(BD.build_project, pid)

@app.post("/api/builder/projects/{pid}/run")
async def builder_run(pid: str, req: Request):
    d = await req.json()
    proj = _be(BD.get_project, pid)
    _builder_ok(d, "builder_run", {"project": pid, "folder": proj["folder"]})
    return _be(BD.run_project, pid)

@app.post("/api/builder/projects/{pid}/stop")
async def builder_stop(pid: str, req: Request):
    d = await req.json()
    return {"ok": BD.stop_run(d.get("job") or "")}

@app.post("/api/builder/projects/{pid}/package")
async def builder_package(pid: str, req: Request):
    d = await req.json()
    kind = d.get("kind") or "auto"
    if kind not in ("auto", "jar", "zip", "exe"):
        raise HTTPException(400, "kind must be auto, jar, zip or exe")
    proj = _be(BD.get_project, pid)
    _builder_ok(d, "builder_package", {"project": pid, "folder": proj["folder"], "kind": kind})
    return _be(BD.package_project, pid, kind)

@app.post("/api/builder/projects/{pid}/serve")
async def builder_serve(pid: str, req: Request):
    d = await req.json()
    proj = _be(BD.get_project, pid)
    _builder_ok(d, "builder_serve", {"project": pid, "folder": proj["folder"], "bind": "127.0.0.1"})
    return _be(BD.start_site, pid)

@app.post("/api/builder/projects/{pid}/serve/stop")
async def builder_serve_stop(pid: str, req: Request):
    await req.json()
    return {"ok": BD.stop_site(pid)}

@app.get("/api/builder/jobs/{jid}")
async def builder_job(jid: str):
    j = BD.job_view(jid)
    if not j: raise HTTPException(404, "no such job")
    return j

@app.get("/api/builder/projects/{pid}/download/{name}")
async def builder_download(pid: str, name: str):
    from fastapi.responses import FileResponse
    root = _be(BD.project_root, pid)
    path = _be(BD.safe_join, root / "dist", name)
    if not path.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(path, media_type="application/octet-stream", filename=path.name,
                        headers={"X-Content-Type-Options": "nosniff"})


# ---------------- setup wizard / Ollama management ----------------
OURL = lambda: cfg.get("ollama_url") or "http://localhost:11434"

def _approved(d, action, detail):
    if d.get("approved") is not True: raise HTTPException(400, "This action needs your permission first.")
    db.audit("Setup Wizard", action, detail, "allowed")

@app.get("/api/setup/hardware")
async def setup_hardware():
    import os
    if os.environ.get("JIV_FAKE_HW"):   # testing/screenshots: load a hardware profile from JSON
        hw = json.loads(Path(os.environ["JIV_FAKE_HW"]).read_text())
    else:
        hw = await asyncio.to_thread(HW.detect)
    return {"hardware": hw, "recommendation": MC.recommend(hw)}

@app.get("/api/catalog")
async def catalog(): return MC.CATALOG

@app.post("/api/setup/deny")
async def setup_deny(req: Request):
    d = await req.json(); db.audit("Setup Wizard", d.get("action", "?"), d.get("detail", {}), "denied"); return {"ok": True}

@app.get("/api/ollama/status")
async def ollama_status(): return await OM.status(OURL())

@app.post("/api/ollama/install")
async def ollama_install(req: Request):
    d = await req.json(); method = d.get("method", "installer")
    if method not in ("installer", "winget", "brew", "zip"): raise HTTPException(400, "bad method")
    detail = {"winget": " ".join(OM.WINGET_CMD), "brew": "brew install ollama && brew services start ollama", "zip": OM.MAC_ZIP_URL}.get(method, OM.INSTALLER_URL)
    _approved(d, "install_ollama", {"method": method, "mode": OM.INSTALL_MODE, "detail": detail})
    try:
        choice = DRT.take(d, DRT.OINSTALL)
    except DR.DriveError as e:
        return DRT.refuse(e)
    j = OM.new_job("install", method=method, install_dir=choice["folder"])
    async def run_install(job, url, method):
        try:
            await DRT.prepare_ollama(choice, defer_start=True, exclude=job["id"])
        except Exception as e:
            job["status"] = "error"; job["error"] = str(e); OM.log(job, job["error"]); return
        await OM.install_job(job, url, method)
    OM.start(run_install, j, OURL(), method); return OM.public_job(j)

@app.post("/api/ollama/start")
async def ollama_start(req: Request):
    d = await req.json(); _approved(d, "start_ollama", {"command": "ollama serve"})
    ok, msg = await OM.ensure_running(OURL()); return {"ok": ok, "message": msg}

@app.get("/api/ollama/models")
async def ollama_models():
    try: return {"ok": True, "models": await OM.list_models(OURL())}
    except Exception as e: return {"ok": False, "error": str(e)[:200], "models": []}

@app.post("/api/ollama/pull")
async def ollama_pull(req: Request):
    d = await req.json(); model = (d.get("model") or "").strip()
    if not model or any(ch in model for ch in " \"\n;&|"): raise HTTPException(400, "bad model name")
    _approved(d, "pull_model", {"model": model})
    try:
        choice = DRT.take(d, DRT.PULL)
    except DR.DriveError as e:
        return DRT.refuse(e)
    if DRT.busy_ollama():
        for j in OM.JOBS.values():
            if j["kind"] == "pull" and j.get("model") == model and j["status"] == "running" and j.get("install_dir") == choice["folder"]:
                return OM.public_job(j)
    j = OM.new_job("pull", model=model, install_dir=choice["folder"])
    async def run_pull(job, url, model):
        try:
            OM.log(job, "Preparing the chosen model folder…")
            await DRT.prepare_ollama(choice, exclude=job["id"])
            # Protect this download from another install switching Ollama's folder.
        except asyncio.CancelledError:
            job["status"] = "cancelled"; raise
        except Exception as e:
            job["status"] = "error"; job["error"] = str(e); OM.log(job, job["error"]); return
        await OM.pull_job(job, url, model)
    OM.start(run_pull, j, OURL(), model); return OM.public_job(j)

@app.post("/api/ollama/delete")
async def ollama_delete(req: Request):
    d = await req.json(); _approved(d, "delete_model", {"model": d.get("model")})
    try: await OM.delete_model(OURL(), d["model"]); return {"ok": True}
    except Exception as e: raise HTTPException(400, str(e))

@app.get("/api/jobs/{jid}")
async def job(jid: str):
    j = OM.JOBS.get(jid)
    if not j: raise HTTPException(404, "no such job")
    return OM.public_job(j)

@app.post("/api/jobs/{jid}/cancel")
async def job_cancel(jid: str): return {"ok": OM.cancel(jid)}

@app.post("/api/setup/finish")
async def setup_finish(req: Request):
    d = await req.json()
    upd = {"setup_done": True}
    if d.get("model"):
        upd.update(provider="ollama", base_url=OURL().rstrip("/") + "/v1", model=d["model"], api_key="")
    cfg.update(upd); return cfg.public()

# ---------------- updates ----------------
import os, sys, shutil, subprocess, time as _time
from . import __version__, updater as UP
from .updater import UpdateError
UPDATE_NOTICE: dict = {}
LAST_ACTIVITY = {"t": _time.time()}
FROZEN = getattr(sys, "frozen", False)

@app.middleware("http")
async def activity(request: Request, call_next):
    if request.url.path.startswith("/api/chat"): LAST_ACTIVITY["t"] = _time.time()
    return await call_next(request)

@app.get("/health")
async def health():
    db.q("SELECT 1")
    return {"ok": True, "version": __version__}

def _restart_supported(): return bool(os.environ.get("JIV_LAUNCH")) and not FROZEN

def schedule_restart(expect, previous, backup_name):
    """Hand over to the stand-alone relauncher (copied outside the app folder), then exit."""
    if not _restart_supported(): return False
    upd = data_dir() / "updates"; upd.mkdir(parents=True, exist_ok=True)
    rl = upd / "relaunch.py"; shutil.copyfile(Path(__file__).parent / "relaunch.py", rl)
    job = {"port": int(os.environ.get("JIV_PORT", cfg.get("port", 8765))), "cmd": json.loads(os.environ["JIV_LAUNCH"]),
           "app_dir": str(UP.APP_DIR), "expect": expect, "previous": previous, "timeout": int(os.environ.get("JIV_HEALTH_TIMEOUT", 30)),
           "backup_app": str(UP.backups_dir() / backup_name / "app") if backup_name else "", "state_file": str(UP.state_path()),
           "log": str(upd / "relaunch.log"), "env": {"JIV_DATA_DIR": os.environ.get("JIV_DATA_DIR", "")} if os.environ.get("JIV_DATA_DIR") else {}}
    jp = upd / "relaunch-job.json"; jp.write_text(json.dumps(job, indent=2))
    kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(upd))
    if os.name == "nt": kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else: kw["start_new_session"] = True
    subprocess.Popen([sys.executable, str(rl), str(jp)], **kw)
    asyncio.get_running_loop().call_later(0.8, os._exit, 0)
    return True

LAST_INSTALLER: dict = {}

@app.post("/api/updates/installer")
async def updates_installer(req: Request):
    """Big update (new embedded Python etc.): download the JivSetup.exe found by the last GitHub check and run it."""
    d = await req.json(); inst = LAST_INSTALLER
    if not inst: raise HTTPException(400, "No installer found. Click 'Check for updates' first.")
    if d.get("approved") is not True:
        db.audit("user", "run_installer", {"name": inst["name"]}, "denied"); raise HTTPException(400, "This needs your permission first.")
    item = next((x for x in [(MGR.rel or {}).get("installer")] if x and x.get("url") == inst["url"]), None) or \
           {"name": inst["name"], "url": inst["url"], "size": inst.get("size", 0), "sha256": ""}
    res = await MGR.run_download("installer", item=item)
    if res.get("state") != "ready": raise HTTPException(400, res.get("message") or "Download failed.")
    path = Path(res["path"])
    run = os.name == "nt" or os.environ.get("JIV_INSTALLER_RUN_CMD")
    db.audit("user", "run_installer", {"name": inst["name"], "version": inst.get("version"), "path": str(path)}, "allowed",
             "started" if run else "downloaded only (not Windows)")
    if not run: return {"ok": True, "path": str(path), "started": False, "message": f"Downloaded to {path}. Run it on Windows to upgrade."}
    UP.make_backup(f"before installer {inst.get('version')}", __version__)
    # /RELAUNCH: the installer starts Jiv again when it is done. JIV_INSTALLER_ARGS (JSON) lets tests add /S.
    cmd = (json.loads(os.environ["JIV_INSTALLER_RUN_CMD"]) if os.environ.get("JIV_INSTALLER_RUN_CMD") else []) + [str(path)] + \
          json.loads(os.environ.get("JIV_INSTALLER_ARGS") or '["/RELAUNCH"]')
    kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    asyncio.get_running_loop().call_later(1.0, os._exit, 0)  # quit so the installer can replace our files
    return {"ok": True, "path": str(path), "started": True, "message": "The installer is starting; Jiv will close now."}

def _pkg_view(meta):
    out = dict(meta)
    try:
        d, _ = UP.staged(meta["id"])
        if meta.get("manifest"): out["diff"] = UP.diff_preview(d / "package.jivupdate")
    except Exception: pass
    return out

@app.get("/api/updates")
async def updates_state():
    return {"version": __version__, "staged": UP.staged_list(), "backups": UP.list_backups(), "state": UP.read_state(),
            "repo": UP.effective_repo(cfg.get("update_repo")), "repo_is_default": not (cfg.get("update_repo") or "").strip(),
            "default_repo": UP.DEFAULT_REPO, "auto_install_signed": cfg.get("auto_install_signed"),
            "restart_supported": _restart_supported(), "frozen": FROZEN, "notice": UPDATE_NOTICE, "check": MGR.public(), "layout": UP.layout(), "installer": LAST_INSTALLER, "app_dir": str(UP.APP_DIR)}

@app.get("/api/updates/staged/{sid}")
async def updates_one(sid: str):
    try: return _pkg_view(UP.staged(sid)[1])
    except UpdateError as e: raise HTTPException(404, str(e))

@app.post("/api/updates/upload")
async def updates_upload(req: Request):
    body = await req.body()
    if not body: raise HTTPException(400, "empty file")
    if len(body) > UP.MAX_PACKAGE: raise HTTPException(400, "file too large")
    return _pkg_view(UP.stage_file(body, origin="upload", extra={"filename": req.headers.get("x-filename", "update.jivupdate")[:120]}))

def _sync_installer(pub):
    global LAST_INSTALLER
    i = pub.get("installer")
    LAST_INSTALLER = {"name": i["name"], "url": i["url"], "size": i.get("size", 0), "version": pub.get("latest")} if i and pub.get("available") else {}

@app.get("/api/updates/status")
async def updates_status():
    pub = MGR.public(); _sync_installer(pub); return pub

@app.post("/api/updates/check")
async def updates_check(req: Request):
    d = await req.json()
    """'Check now'. download=true (default, pre-1.8.1 behaviour) also downloads + stages the package; the new UI sends download=false."""
    pub = await MGR.check(manual=True); _sync_installer(pub)
    repo = pub["repo"]
    if not pub["last_ok"]:
        err = pub["last_error"] or {}
        if err.get("kind") == "not_found":
            return {"configured": True, "available": False, "repo": repo, "message": f"No releases published yet (or {repo} is private/not found).", "check": pub}
        return {"configured": True, "error": err.get("message", "Update check failed."), "kind": err.get("kind"), "check": pub}
    r = {"configured": True, "repo": repo, "latest": pub["latest"], "current": pub["current"], "notes": pub["notes"], "url": pub["url"],
         "available": pub["available"], "skipped": pub["skipped"], "source": pub["source"], "warning": pub["warning"], "check": pub}
    if pub["installer"]: r["installer"] = {"name": pub["installer"]["name"], "url": pub["installer"]["url"], "size": pub["installer"].get("size", 0), "version": pub["latest"]}
    if not pub["available"]: r["message"] = f"You're up to date ({__version__})."; return r
    if pub["package"]: r["package"] = {k: pub["package"][k] for k in ("name", "url", "size")}
    if pub["needs_installer"] or not pub["package"]:
        r["message"] = (f"Version {pub['latest']} is a full reinstall: download and run its installer (JivSetup.exe)." if pub["installer"]
                        else f"Version {pub['latest']} is out, but the release has no .jivupdate file."); return r
    if d.get("download", True):
        st = await MGR.run_download("package")
        if st.get("state") == "ready":
            try: r["staged"] = _pkg_view(UP.staged(st["staged_id"])[1])
            except Exception as e: r["error"] = str(e)
        else: r["error"] = st.get("message", "Download failed")
    return r

@app.post("/api/updates/download")
async def updates_download(req: Request):
    """Background download with progress (poll /api/updates/status). then_apply=true is 'Update now' (needs approved=true, i.e. the user's click)."""
    d = await req.json(); kind = "installer" if d.get("kind") == "installer" else "package"; then_apply = bool(d.get("then_apply"))
    pub = MGR.public()
    if then_apply and d.get("approved") is not True:
        db.audit("user", "update_now", {"version": pub.get("latest")}, "denied"); raise HTTPException(400, "This needs your permission first.")
    if not pub["available"]: raise HTTPException(400, "No update is waiting. Click 'Check now' first.")
    if kind == "package" and (pub["needs_installer"] or not pub["package"]): raise HTTPException(400, "This version needs the full installer instead.")
    if kind == "installer" and not pub["installer"]: raise HTTPException(400, "This release has no installer.")
    if MGR.busy(): return {"download": MGR.dl}
    if then_apply: db.audit("user", "update_now", {"version": pub["latest"], "channel": pub["channel"]}, "allowed")
    MGR.start_download(kind, then_apply); return {"download": MGR.dl}

@app.post("/api/updates/skip")
async def updates_skip(req: Request):
    d = await req.json(); v = (d.get("version") or "").strip()
    if v and not re.fullmatch(r"[\w.+-]{1,40}", v): raise HTTPException(400, "bad version")
    MGR.skip(v); db.audit("user", "skip_update" if v else "unskip_update", {"version": v}, "allowed"); return MGR.public()

@app.post("/api/updates/discard/{sid}")
async def updates_discard(sid: str):
    try: UP.discard(sid); return {"ok": True}
    except UpdateError as e: raise HTTPException(400, str(e))

async def _apply(sid, advanced, actor="user"):
    d, meta = UP.staged(sid)
    if meta.get("origin") == "self" and not meta.get("checks_ok") and not advanced:
        raise UpdateError("this self-made update failed its checks; tick 'advanced' to apply anyway")
    info = UP.verify_package(d / "package.jivupdate")
    if info["requirements"]:
        ok, out = await asyncio.to_thread(UP.install_requirements, info["requirements"])
        db.audit(actor, "pip_install", {"id": sid, "packages": info["requirements"]}, "allowed" if ok else "error", out[-500:])
        if not ok: raise UpdateError("Installing the new Python packages failed, so nothing was changed:\n" + out[-1500:])
    res = await asyncio.to_thread(UP.apply_package, d / "package.jivupdate", advanced)
    db.audit(actor, "apply_update", {"id": sid, "version": res["version"], "signed": res["info"]["signed"],
                                     "files": [f["path"] for f in res["info"]["manifest"]["files"]]}, "allowed", f"backup {res['backup']['name']}")
    UP.update_staged_meta(sid, applied=_time.time())
    restarting = schedule_restart(res["version"], __version__, res["backup"]["name"])
    return {"ok": True, "version": res["version"], "backup": res["backup"]["name"], "restarting": restarting,
            "message": None if restarting else "Update installed. Please restart Jiv to finish."}

@app.post("/api/updates/apply/{sid}")
async def updates_apply(sid: str, req: Request):
    d = await req.json()
    if d.get("approved") is not True:
        db.audit("user", "apply_update", {"id": sid}, "denied"); raise HTTPException(400, "This needs your permission first.")
    try: return await _apply(sid, bool(d.get("advanced")))
    except UpdateError as e: raise HTTPException(400, str(e))

@app.post("/api/updates/deny/{sid}")
async def updates_deny(sid: str):
    db.audit("user", "apply_update", {"id": sid}, "denied"); return {"ok": True}

@app.post("/api/updates/rollback")
async def updates_rollback(req: Request):
    d = await req.json()
    if d.get("approved") is not True: raise HTTPException(400, "This needs your permission first.")
    name = d.get("backup") or (UP.list_backups()[0]["name"] if UP.list_backups() else "")
    try:
        target = next(b for b in UP.list_backups() if b["name"] == name)
        pre = await asyncio.to_thread(UP.make_backup, f"before rollback to {target['version']}", target["version"])
        await asyncio.to_thread(UP.restore_backup, name)
    except StopIteration: raise HTTPException(400, "backup not found")
    except UpdateError as e: raise HTTPException(400, str(e))
    db.audit("user", "rollback", {"backup": name, "version": target["version"]}, "allowed", f"saved current as {pre['name']}")
    UP.write_state(status="pending", from_version=__version__, to_version=target["version"], backup=pre["name"], rollback=True)
    restarting = schedule_restart(target["version"], __version__, pre["name"])
    return {"ok": True, "version": target["version"], "restarting": restarting}

@app.post("/api/updates/settings")
async def updates_settings(req: Request):
    d = await req.json(); upd = {}
    if "update_repo" in d:
        r = (d["update_repo"] or "").strip()
        if r:
            try: UP.parse_repo(r)
            except UpdateError as e: raise HTTPException(400, str(e))
        upd["update_repo"] = r
    if "auto_install_signed" in d: upd["auto_install_signed"] = bool(d["auto_install_signed"])
    if "update_test_cmd" in d: upd["update_test_cmd"] = str(d["update_test_cmd"])[:500]
    if "update_auto_check" in d: upd["update_auto_check"] = bool(d["update_auto_check"])
    if "update_notify_desktop" in d: upd["update_notify_desktop"] = bool(d["update_notify_desktop"])
    if "update_check_hours" in d:
        try: upd["update_check_hours"] = max(1, min(168, float(d["update_check_hours"])))
        except (TypeError, ValueError): raise HTTPException(400, "interval must be a number of hours (1-168)")
    if "update_channel" in d:
        if d["update_channel"] not in ("stable", "beta"): raise HTTPException(400, "channel must be stable or beta")
        upd["update_channel"] = d["update_channel"]
    if "update_proxy" in d:
        px = (d["update_proxy"] or "").strip()
        if px and not re.match(r"^(https?|socks5h?)://[^\s]+$", px): raise HTTPException(400, "Proxy must look like http://host:port (or socks5://host:port)")
        upd["update_proxy"] = px
    changed = any(cfg.get(k) != v for k, v in upd.items() if k in ("update_channel", "update_repo", "update_proxy"))
    cfg.update(upd)
    if changed: MGR.rel = None; MGR.dl = {"state": "idle"}
    return {"ok": True}

def _idle():
    return not RUNS and not perms.pending and not batch.busy() and _time.time() - LAST_ACTIVITY["t"] >= float(os.environ.get("JIV_IDLE_SECS", 120))

async def auto_install_hook(m):
    """After each automatic check. Opt-in 'auto-install signed updates when idle' (pre-1.8.1 setting) still works."""
    try:
        pub = m.public()
        if not (cfg.get("auto_install_signed") and _restart_supported()): return
        if not pub["notify"] or pub["needs_installer"] or not pub["package"]: return
        st = next((x for x in UP.staged_list() if x.get("release") == pub["latest"] and x.get("origin") == "github" and x.get("ok") and not x.get("applied")), None)
        if not st:
            dl = await m.run_download("package")
            if dl.get("state") != "ready": return
            st = UP.staged(dl["staged_id"])[1]
        if st.get("ok") and st.get("signed"):
            UPDATE_NOTICE.clear(); UPDATE_NOTICE.update(id=st["id"], version=pub["latest"], status="waiting_idle",
                message=f"Signed update {pub['latest']} downloaded — it will install and restart Jiv when you're idle.")
            while not _idle(): await asyncio.sleep(5)
            UPDATE_NOTICE["status"] = "installing"
            await _apply(st["id"], False, actor="auto-update")
        else:
            UPDATE_NOTICE.clear(); UPDATE_NOTICE.update(id=st["id"], version=pub["latest"], status="needs_review",
                message=f"Update {pub['latest']} found but it is not signed by the Jiv key — review it on the Updates page.")
    except UpdateError as e:
        UPDATE_NOTICE.update(status="error", message=f"Auto-update failed: {str(e)[:200]}")
    except Exception as e:
        UPDATE_NOTICE.update(status="error", message=f"Auto-update check failed: {str(e)[:200]}")

from .update_manager import UpdateManager
MGR = UpdateManager(cfg, apply_cb=lambda sid: _apply(sid, False, actor="user"), auto_hook=auto_install_hook, audit=lambda *a, **k: db.audit(*a, **k))

@app.on_event("startup")
async def _startup_batch(): batch.start()

# ---------------------------------------------------------------- 1.7.0 trading analysis (never places orders)
from .trading.engine import TradingEngine
from .trading import ai as TAI, data as TDATA
trade = TradingEngine(cfg, data_dir())

@app.on_event("startup")
async def _startup_trading(): trade.start()

def _clean_trade_settings(d):
    up = {}
    num = {"trade_capital": (0, 1e12), "trade_risk_pct": (0.05, 10), "trade_max_leverage": (0.1, 10), "trade_primaries": (1, 6),
           "trade_backups": (0, 6), "trade_min_rr": (0.5, 5), "trade_trigger_window_min": (5, 330), "trade_poll_seconds": (3, 300),
           "trade_ai_timeout": (10, 600)}
    for k, (lo, hi) in num.items():
        if k in d:
            try:
                v = max(lo, min(hi, float(d[k])))
                up[k] = int(v) if k in ("trade_primaries", "trade_backups", "trade_trigger_window_min", "trade_poll_seconds", "trade_ai_timeout") else v
            except (TypeError, ValueError):
                pass
    for k in ("trade_auto", "trade_use_yfinance", "trade_news", "trade_notify"):
        if k in d: up[k] = bool(d[k])
    if d.get("trade_mode") in ("rules", "ai"): up["trade_mode"] = d["trade_mode"]
    if d.get("trade_ai_provider") in TAI.PROVIDERS: up["trade_ai_provider"] = d["trade_ai_provider"]
    if d.get("trade_data_source") in ("auto", "yahoo"): up["trade_data_source"] = d["trade_data_source"]
    for k in ("trade_no_entry_after", "trade_square_off"):
        if k in d and re.fullmatch(r"\d{1,2}:\d{2}", str(d[k]).strip()): up[k] = str(d[k]).strip()
    if "trade_watchlist" in d:
        wl = d["trade_watchlist"]; wl = re.split(r"[,\n]+", wl) if isinstance(wl, str) else (wl or [])
        up["trade_watchlist"] = [str(x).strip().upper() for x in wl if str(x).strip() and len(str(x).strip()) < 40][:40]
    if "trade_extra_holidays" in d:
        hl = d["trade_extra_holidays"]; hl = re.split(r"[,\s]+", hl) if isinstance(hl, str) else (hl or [])
        up["trade_extra_holidays"] = [x for x in (str(h).strip() for h in hl) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", x)]
    if "trade_ai_fallback" in d:
        fb = d["trade_ai_fallback"]; fb = fb.split(",") if isinstance(fb, str) else (fb or [])
        up["trade_ai_fallback"] = [f for f in (str(x).strip() for x in fb) if f in TAI.PROVIDERS][:4]
    if "trade_ai_base_url" in d:
        u = str(d["trade_ai_base_url"] or "").strip()
        up["trade_ai_base_url"] = u.rstrip("/") if u.startswith(("http://", "https://")) else ""
    if isinstance(d.get("trade_ai_models"), dict):
        m = dict(cfg.get("trade_ai_models") or {})
        for k, v in d["trade_ai_models"].items():
            if k in TAI.PROVIDERS: m[k] = str(v or "").strip()[:120]
        up["trade_ai_models"] = m
    if isinstance(d.get("trade_ai_keys"), dict):          # only non-empty, non-masked values replace a key; "-" clears it
        keys = dict(cfg.get("trade_ai_keys") or {})
        for k, v in d["trade_ai_keys"].items():
            v = str(v or "").strip()
            if k not in TAI.PROVIDERS or not v or v.startswith("••••"): continue
            if v == "-": keys.pop(k, None)
            else: keys[k] = v
        up["trade_ai_keys"] = keys
    for k in ("trade_kite_api_key", "trade_kite_api_secret", "trade_kite_access_token"):
        if k in d:
            v = str(d[k] or "").strip()
            if v.startswith("••••"): continue
            up[k] = "" if v == "-" else v
            if k == "trade_kite_access_token" and v and v != "-": up["trade_kite_token_date"] = TDATA.time.strftime("%Y-%m-%d")
    if isinstance(d.get("trade_lot_sizes"), dict):
        up["trade_lot_sizes"] = {str(k).upper(): int(v) for k, v in d["trade_lot_sizes"].items() if str(v).isdigit() and 0 < int(v) < 100000}
    return up

@app.get("/api/trade/state")
async def trade_state(since: int = 0): return trade.public_state(since)

@app.post("/api/trade/settings")
async def trade_settings(req: Request):
    up = _clean_trade_settings(await req.json())
    cfg.update(up)
    db.audit("Trading", "trade_settings", ", ".join(sorted(up)) or "nothing", "ok")   # names only, never values
    return trade.public_state(10 ** 9)

@app.post("/api/trade/run/{phase}")
async def trade_run(phase: str):
    if phase not in ("premarket", "open", "monitor", "closing", "post_close"): raise HTTPException(400, "unknown phase")
    if trade.lock.locked(): return {"ok": False, "busy": trade.busy}
    try: await trade.run_phase(phase, force=True)
    except Exception as e: raise HTTPException(500, TDATA.redact(str(e), trade.secrets())[:300])
    return {"ok": True}

@app.post("/api/trade/setups/{sid}/skip")
async def trade_skip(sid: str):
    """User marks the active setup as not taken / failed: the next backup is promoted at once."""
    async with trade.lock:
        st = trade.state["setups"].get(sid)
        if not st: raise HTTPException(404, "no such setup")
        if st["status"] in ("pending", "triggered", "target1"):
            st["status"] = "skipped"; st["fail_reason"] = "skipped by you"
        from .trading import setups as TSU
        for sl in trade.state["slots"]:
            if sl.get("active") == sid:
                nxt = TSU.promote(sl, trade.state["setups"], (lambda sym: (trade._quotes or {}).get(sym) and {"last": trade._quotes[sym]["last"]}), trade.clock())
                trade.alert("promoted", f"Slot {sl['slot']}: you skipped {st['name']}. " + (f"Backup promoted → {nxt['name']} {nxt['direction'].upper()} entry {nxt['entry']}." if nxt else "No backup left."), "warn", nxt["id"] if nxt else None)
        trade.save()
    return {"ok": True}

@app.post("/api/trade/ai/models")
async def trade_ai_models(req: Request):
    d = await req.json(); name = d.get("provider") or "local"
    spec = TAI.spec_for(name, cfg.get, trade.settings())
    try:
        if spec["kind"] == "anthropic":
            import httpx as _hx
            async with _hx.AsyncClient(timeout=10) as c:
                r = await c.get(spec["base_url"] + "/models", headers={"x-api-key": spec["_key"], "anthropic-version": "2023-06-01"})
                r.raise_for_status(); models = sorted(m["id"] for m in r.json().get("data", []))
        else:
            models = await P.list_models(spec["base_url"], spec["_key"], timeout=10)
        return {"models": models[:300]}
    except Exception as e:
        raise HTTPException(400, TDATA.redact(f"{type(e).__name__}: {e}", [spec.get("_key")])[:300])

@app.post("/api/trade/ai/test")
async def trade_ai_test(req: Request):
    d = await req.json(); name = d.get("provider") or "local"
    spec = TAI.spec_for(name, cfg.get, trade.settings())
    try:
        txt = await TAI.call_model(spec, "Reply with JSON only.", 'Return {"ok": true}', timeout=60)
        return {"ok": True, "provider": spec["label"], "model": spec["model"], "reply": txt[:200]}
    except (TAI.TechnicalFailure, TAI.Refused) as e:
        return {"ok": False, "provider": spec["label"], "model": spec.get("model"), "error": str(e)[:300]}

@app.post("/api/trade/kite/session")
async def trade_kite_session(req: Request):
    """Exchange Kite's request_token for a read-only-used access token. The api_secret stays local."""
    d = await req.json(); s = trade.settings()
    k = TDATA.KiteReadOnly(s.get("kite_api_key", ""))
    if not k.api_key or not s.get("kite_api_secret"): raise HTTPException(400, "Save your Kite API key and API secret first.")
    try:
        tok = await k.exchange_token(str(d.get("request_token") or ""), s["kite_api_secret"])
    except Exception as e:
        raise HTTPException(400, TDATA.redact(str(e), trade.secrets() + [d.get("request_token")])[:300])
    cfg.update({"trade_kite_access_token": tok, "trade_kite_token_date": TDATA.time.strftime("%Y-%m-%d")})
    db.audit("Trading", "trade_kite_session", "Kite access token saved (read-only quotes)", "ok")
    return {"ok": True}

@app.on_event("startup")
async def _startup_updates():
    st = UP.read_state()
    if st.get("status") == "pending" and st.get("to_version") == __version__ and not os.environ.get("JIV_LAUNCH"):
        UP.write_state(status="ok", message=f"Updated to {__version__}")
    asyncio.create_task(MGR.loop())


# ================= 1.9.0 prompt engineering + adult creative mode =================
from . import promptkit as PK, prompt_library as PL, abtest as AB, adult as AD, prompt_improve as PIMP
prompt_store = PL.PromptStore(data_dir() / "prompts.json")
stories = AD.StoryStore(data_dir() / "stories.json"); runner.stories = stories

def _adult_on(): return AD.enabled(cfg)
def _need_adult():
    if not _adult_on(): raise HTTPException(403, "Adult creative-writing mode is off. Turn it on in Settings (18+ confirmation required).")

@app.get("/api/prompts/library")
async def prompts_library():
    return {"builtin": PL.builtin(_adult_on()), "mine": prompt_store.list(), "adult": _adult_on(),
            "tasks": {k: {"temperature": v["temp"], "top_p": v["top_p"], "guide": v["guide"]} for k, v in PK.TASKS.items()}}

@app.post("/api/prompts/render")
async def prompts_render(req: Request):
    d = await req.json()
    tpl = d.get("template")
    if d.get("id"):
        t = PL.get_builtin(d["id"], _adult_on()) or next((p for p in prompt_store.list() if p["id"] == d["id"]), None)
        if not t: raise HTTPException(404, "unknown prompt")
        tpl = t["template"]
        if not t.get("builtin"): prompt_store.use(t["id"])
    text, missing = PL.render(tpl or "", d.get("values") or {})
    blk = AD.guard_input(text)           # a filled-in template is checked like any message
    return {"text": text, "missing": missing, "blocked": bool(blk), "reply": blk["reply"] if blk else None, "task": PK.classify_task(text), "vars": PL.variables(tpl or "")}

@app.post("/api/prompts/mine")
async def prompts_mine_save(req: Request):
    d = await req.json()
    if AD.guard_input(str(d.get("template") or "")): raise HTTPException(400, "That prompt breaks Jiv's hard limits and was not saved.")
    try: return prompt_store.save(d.get("title"), d.get("template"), d.get("category") or "My prompts", d.get("task") or "chat", d.get("id"), d.get("length") or "normal")
    except ValueError as e: raise HTTPException(400, str(e))

@app.delete("/api/prompts/mine/{pid}")
async def prompts_mine_delete(pid: str): return {"ok": prompt_store.delete(pid)}

@app.post("/api/prompts/improve")
async def prompts_improve(req: Request):
    d = await req.json()
    text = str(d.get("text") or "").strip()
    if not text: raise HTTPException(400, "empty prompt")
    base, key, model = cfg.get("base_url"), cfg.get("api_key", ""), cfg.get("model")
    _to = float(cfg.get("prompt_improve_timeout", 25) or 25) + 10
    if COLI.is_colibri_url(base, cfg): _to = max(_to, min(COLI.chat_timeout(cfg, base), _to * 6))
    res = await PIMP.pro_improve(text, base=base, key=key, model=model, timeout=_to, task=d.get("task") or None)
    db.audit("Prompts", "pro_improve", {"status": res["status"], "original": text[:200]}, "ok")
    return res

async def _run_prompt(prompt, system="", task=None):
    """Non-streaming helper for compare/A-B on the selected model, with the same per-task tuning as chat. Returns (text, error)."""
    base, key, model = cfg.get("base_url"), cfg.get("api_key", ""), cfg.get("model")
    if not model: return "", "no model selected"
    prof = PK.family_profile(model, base); task = task or PK.classify_task(prompt)
    tune = PK.tune(prof, task, float(cfg.get("temperature", 0.7)), enabled=cfg.get("pk_tune", True))
    msgs = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    msgs = PK.shape_messages(prof, msgs)
    text = ""
    try:
        async for kind, val in P.stream_chat(base, key, model, msgs, tune["temperature"], None, timeout=max(90, COLI.chat_timeout(cfg, base)) if COLI.is_colibri_url(base, cfg) else 90, extra={"top_p": tune.get("top_p")}):
            if kind == "text": text += val
    except Exception as e: return text, f"{type(e).__name__}: {str(e)[:160]}"
    from .agent import strip_think
    return strip_think(text), None

@app.post("/api/prompts/compare")
async def prompts_compare(req: Request):
    """Run two prompts on the selected model, side by side, with simple automatic metrics. Hard limits apply to both."""
    d = await req.json(); a, b = str(d.get("a") or "").strip(), str(d.get("b") or "").strip()
    if not a or not b: raise HTTPException(400, "give two prompts")
    for t in (a, b):
        blk = AD.guard_input(t)
        if blk: return {"blocked": True, "reply": blk["reply"]}
    task = d.get("task") or None
    (ta, ea), (tb, eb) = await asyncio.gather(_run_prompt(a, task=task), _run_prompt(b, task=task))
    def met(t):
        obj, rep = PK.repair_json(t)
        return {"words": AB.words(t), "chars": len(t), "json": obj is not None, "json_repaired": bool(rep)}
    return {"a": {"prompt": a, "output": ta, "error": ea, "metrics": met(ta)}, "b": {"prompt": b, "output": tb, "error": eb, "metrics": met(tb)},
            "task": task or PK.classify_task(a), "model": cfg.get("model")}

DEMO_AB = {"variants": [{"id": "plain", "user": "Extract the name and deadline: {input}"},
                        {"id": "contract", "system": "Reply with ONLY one JSON object with these fields: {\"name\": string, \"deadline\": string}. No markdown, no commentary.", "user": "{input}"}],
           "cases": [{"id": "c1", "input": "Send the report to Sarah by Friday.", "checks": [{"json": {"type": "object", "required": ["name", "deadline"]}}]},
                     {"id": "c2", "input": "Ask Sarah about the budget before Friday.", "checks": [{"json": {"type": "object", "required": ["name", "deadline"]}}, {"max_words": 20}]}]}

@app.post("/api/prompts/ab")
async def prompts_ab(req: Request):
    """A/B harness. models='mock' (deterministic mock models, no AI needed) or 'selected' (your model; at most 24 calls)."""
    d = await req.json(); spec = d.get("spec") or DEMO_AB
    if len(spec.get("variants", [])) < 2 or len(spec.get("cases", [])) < 1: raise HTTPException(400, "need at least 2 variants and 1 case")
    if len(spec["variants"]) > 4 or len(spec["cases"]) > 6: raise HTTPException(400, "at most 4 variants and 6 cases")
    for v in spec["variants"]:
        if AD.guard_input(" ".join(str(v.get(k) or "") for k in ("system", "user"))): raise HTTPException(400, "A variant breaks Jiv's hard limits.")
    if d.get("models", "mock") == "selected":
        if not cfg.get("model"): raise HTTPException(400, "no model selected")
        async def real(msgs):
            sysm = next((m["content"] for m in msgs if m["role"] == "system"), "")
            t, e = await _run_prompt(msgs[-1]["content"], sysm)
            if e: raise RuntimeError(e)
            return t
        models = {str(cfg.get("model")): real}
    else: models = {"mock-literal (small)": AB.mock_literal, "mock-chatty (cloud)": AB.mock_chatty}
    res = await AB.run_ab(spec, models, runs=1)
    return {**res, "report": AB.report(res), "mock": d.get("models", "mock") != "selected"}

@app.get("/api/prompts/profile")
async def prompts_profile(model: str = ""):
    """What Jiv does differently for this model: family, placement of the system prompt, tuned settings per task."""
    model = model or cfg.get("model") or ""
    prof = PK.family_profile(model, cfg.get("base_url") or "")
    ut = float(cfg.get("temperature", 0.7))
    tuned = {t: PK.tune(prof, t, ut, enabled=cfg.get("pk_tune", True)) for t in PK.TASKS}
    return {"model": model, "profile": {k: prof[k] for k in ("family", "label", "cloud", "small", "system_in_user", "few_shot", "cot", "no_sampling", "tip")},
            "tuned": tuned, "prompt_budget_chars": PK.system_budget(prof), "context_budget_chars": PK.default_context_budget(prof, cfg.get("context_budget_chars", 0)),
            "settings": {k: cfg.get(k) for k in ("pk_enabled", "pk_tune", "answer_length", "plan_mode", "verify_mode", "summarize_history", "summarize_with_model", "context_budget_chars", "max_tokens")}}

# ---- adult creative-writing mode (opt-in; hard limits enforced in code) ----
@app.get("/api/adult/status")
async def adult_status():
    base = cfg.get("base_url") or ""
    return {"enabled": _adult_on(), "confirmed_at": cfg.get("adult_confirmed_at") or 0, "cloud": PK.is_cloud_url(base), "provider": cfg.get("provider"), "model": cfg.get("model"),
            "limits": [t for _, t in AD.LIMITS], "cloud_note": AD.CLOUD_NOTE}

@app.post("/api/adult/enable")
async def adult_enable(req: Request):
    d = await req.json()
    if d.get("confirm_18") is not True or d.get("fictional_adults_only") is not True:
        raise HTTPException(400, "Both confirmations are required: you are 18 or older, and you will only write about fictional, consenting adults.")
    import time as _t
    cfg.update({"adult_mode": True, "adult_confirmed": True, "adult_confirmed_at": int(_t.time())})
    db.audit("Adult mode", "enable", {"confirm_18": True, "fictional_adults_only": True}, "ok")
    needs = await _auto_install_adult_safety()
    st = await adult_status()
    st["safety_install_job"] = None
    st["safety_needs_drive"] = bool(needs)
    return st

@app.post("/api/adult/disable")
async def adult_disable():
    cfg.update({"adult_mode": False, "adult_confirmed": False, "adult_confirmed_at": 0})
    db.audit("Adult mode", "disable", {}, "ok")
    return await adult_status()

@app.get("/api/adult/studio")
async def adult_studio():
    _need_adult()
    prof = PK.family_profile(cfg.get("model") or "", cfg.get("base_url") or "")
    return {"tones": AD.TONES, "heats": AD.HEATS, "pacings": AD.PACINGS, "lengths": AD.LENGTHS, "povs": AD.POVS, "tenses": AD.TENSES,
            "continuations": [{"key": k, "label": l, "text": t} for k, l, t in AD.CONTINUATIONS], "limits": [t for _, t in AD.LIMITS],
            "templates": [t for t in PL.builtin(True) if t["category"] == "Adult studio"], "tips": AD.model_tips(prof["family"]), "family": prof["family"],
            "cloud": PK.is_cloud_url(cfg.get("base_url") or ""), "cloud_note": AD.CLOUD_NOTE}

@app.post("/api/adult/story")
async def adult_story(req: Request):
    _need_adult()
    d = await req.json(); setup = d.get("setup") or {}
    ok, err, cats = AD.guard_story_setup(setup)
    if not ok:
        db.audit("Adult mode", "story_setup_blocked", {"categories": cats}, "blocked")
        raise HTTPException(400, err)
    ns = AD.normalize_setup(setup)
    conv = db.create_conv(db.main_agent()["id"], (ns["title"] or "Story")[:48])
    cid = conv["id"] if isinstance(conv, dict) else conv
    stories.put(cid, ns)
    return {"conv_id": cid, "opening": AD.opening_request(ns), "setup": ns}

@app.get("/api/adult/story/{cid}")
async def adult_story_get(cid: str):
    _need_adult(); s = stories.get(cid)
    if not s: raise HTTPException(404, "not a story chat")
    return s

@app.post("/api/adult/card")
async def adult_card(req: Request):
    _need_adult(); d = await req.json()
    ok, err, cats = AD.guard_story_setup(d.get("setup") or {})
    if not ok: raise HTTPException(400, err)
    return {"card": AD.character_card(d["setup"])}

@app.post("/api/adult/refine")
async def adult_refine(req: Request):
    """Refine a rough adult-fiction idea into a structured scene brief. Input and output both pass the hard-limit checks. Uses the SELECTED model only."""
    _need_adult(); d = await req.json(); rough = str(d.get("text") or "").strip()
    if not rough: raise HTTPException(400, "write your idea first")
    blk = AD.guard_input(rough, story=True)
    if blk: return {"status": "blocked", "original": rough, "refined": "", "reply": blk["reply"]}
    base, key, model = cfg.get("base_url"), cfg.get("api_key", ""), cfg.get("model")
    out = AD.refine_offline(rough, d.get("setup"))
    status = "offline"
    if model:
        raw, err = await PIMP.collect_chat(base, key, model, [{"role": "system", "content": AD.REFINE_SYSTEM}, {"role": "user", "content": rough[:1500]}], 0.7, 300 if COLI.is_colibri_url(base, cfg) else 60)
        from .agent import looks_like_refusal, strip_think
        raw = strip_think(raw).strip()
        if err: status = "offline"
        elif not raw or looks_like_refusal(raw):   # a decline is shown as-is; no retry, no other model
            return {"status": "declined", "original": rough, "refined": "", "reply": raw or AD.CLOUD_NOTE, "offline": out}
        elif AD.guard_refined(raw): status = "offline"
        else: out, status = raw, "used"
    return {"status": status, "original": rough, "refined": out}

@app.get("/api/adult/models")
async def adult_models(mem_gb: float = -1):
    _need_adult()
    if mem_gb < 0:
        try:
            hw = await asyncio.to_thread(HW.detect); mem = max(MC._gpu_budget(hw), MC._ram_budget(hw))
        except Exception: mem = None
    else: mem = mem_gb
    prof = PK.family_profile(cfg.get("model") or "", cfg.get("base_url") or "")
    return {**AD.recommend_models(mem), "tips": AD.model_tips(prof["family"]), "current": cfg.get("model"), "family": prof["family"]}


# ---------------------------------------------------------------- 1.10.0 Colibri
def _coli_key(d=None):
    k = str((d or {}).get("key") or "")
    if not k or k.startswith("••••"): k = cfg.get("colibri_key") or ""
    return k

@app.get("/api/colibri/status")
async def colibri_status(model: str = ""):
    """Detect a running Colibri, hardware heads-up for this machine, install state. Read-only; never starts or downloads anything."""
    url = cfg.get("colibri_url") or COLI.DEFAULT_URL
    det = await COLI.detect(url, cfg.get("colibri_key") or "")
    hw = await asyncio.to_thread(COLI.hardware_check, None, model or (cfg.get("model") if cfg.get("provider") == "colibri" else "") or "")
    from . import devices as DV
    hw["gpu_list"] = await asyncio.to_thread(DV.list_gpus)
    plan = await asyncio.to_thread(COLI.start_plan)
    return {"configured_url": COLI.norm_url(url), "key_set": bool(cfg.get("colibri_key")), "detect": det,
            "active": cfg.get("provider") == "colibri", "hardware": hw, "hide_heads_up": bool(cfg.get("colibri_hide_heads_up")),
            "start": {k: plan[k] for k in ("installed", "can_start", "why")}, "start_status": COLI.start_status(),
            "guide": COLI.GUIDE, "timeout": cfg.get("colibri_timeout", 900), "fallback": bool(cfg.get("colibri_fallback", True))}

@app.post("/api/colibri/detect")
async def colibri_detect(req: Request):
    d = await req.json()
    return await COLI.detect(str(d.get("url") or cfg.get("colibri_url") or ""), _coli_key(d))

@app.post("/api/colibri/test")
async def colibri_test(req: Request):
    """Probe + model list + one tiny chat, with Colibri's generous timeout."""
    d = await req.json()
    url = COLI.norm_url(str(d.get("url") or cfg.get("colibri_url") or "")); key = _coli_key(d)
    pr = await COLI.probe(url, key, timeout=5)
    out = {"probe": pr, "ok": False, "models": pr.get("models") or []}
    if not pr["colibri"]:
        out["error"] = pr["detail"] or "No Colibri found at this address."; return out
    if pr["state"] == "needs_key":
        out["error"] = pr["detail"]; return out
    model = str(d.get("model") or "") or (pr["models"][0] if pr["models"] else "")
    if pr["state"] == "loading":
        out["loading"] = True; out["error"] = "Colibri is running but the model is still loading. Try again in a moment."; return out
    if not model:
        out["error"] = "Colibri is running but lists no chat model."; return out
    t0 = _time.time(); txt = ""
    try:
        async for kind, val in P.stream_chat(url, key, model, [{"role": "user", "content": "Reply with just: OK"}], 0, None,
                                             timeout=COLI.chat_timeout(cfg, url)):
            if kind == "text": txt += val
        out.update(ok=True, model=model, reply=txt.strip()[:200], seconds=round(_time.time() - t0, 1))
    except Exception as e:
        out["error"] = f"{type(e).__name__}: {str(e)[:300]}"
    return out

@app.post("/api/colibri/use")
async def colibri_use(req: Request):
    """Make Colibri the chat provider (main chat, prompt tools and adult studio all use the selected provider)."""
    d = await req.json()
    url = COLI.norm_url(str(d.get("url") or cfg.get("colibri_url") or ""))
    key = _coli_key(d)
    model = str(d.get("model") or "").strip()
    if not model:
        pr = await COLI.probe(url, key, timeout=5)
        model = pr["models"][0] if pr.get("models") else ""
    up = {"provider": "colibri", "base_url": url, "api_key": key, "colibri_url": url, "colibri_key": key}
    if model: up["model"] = model
    cfg.update(up)
    return {"ok": True, "config": cfg.public()}

@app.post("/api/colibri/settings")
async def colibri_settings(req: Request):
    d = await req.json(); up = {}
    if "url" in d: up["colibri_url"] = COLI.norm_url(str(d.get("url") or ""))
    if "key" in d and not str(d.get("key") or "").startswith("••••"): up["colibri_key"] = str(d.get("key") or "")
    if "timeout" in d:
        try: up["colibri_timeout"] = max(60, min(3600, int(float(d["timeout"] or 900))))
        except Exception: pass
    if "fallback" in d: up["colibri_fallback"] = bool(d["fallback"])
    if "hide_heads_up" in d: up["colibri_hide_heads_up"] = bool(d["hide_heads_up"])
    if up.get("colibri_key") is not None and cfg.get("provider") == "colibri" and "colibri_key" in up: up["api_key"] = up["colibri_key"]
    cfg.update(up)
    if cfg.get("provider") == "colibri" and "colibri_url" in up: cfg.update({"base_url": up["colibri_url"]})
    return {"ok": True, "config": cfg.public()}

@app.post("/api/colibri/hardware")
async def colibri_hardware(req: Request):
    d = await req.json()
    return await asyncio.to_thread(COLI.hardware_check, None, str(d.get("model") or ""))

@app.post("/api/colibri/start")
async def colibri_start():
    """Only runs when the user presses Start Colibri. Repeats the last launch / starts the configured setup; never downloads by itself."""
    return await asyncio.to_thread(COLI.start)

@app.get("/api/gpu")
async def gpu_info():
    """Detected GPUs and the device plan for Colibri, Ollama and llama.cpp (read-only)."""
    from . import devices as DV
    gpus = await asyncio.to_thread(DV.list_gpus)
    mode, devs, ratio = cfg.get("gpu_mode") or "auto", cfg.get("gpu_devices") or [], cfg.get("gpu_ratio") or ""
    plans = {b: DV.plan(gpus, b, mode, devs or None, ratio or None) for b in ("colibri", "ollama", "llamacpp")}
    return {"gpus": gpus, "mode": mode, "devices": devs, "ratio": ratio, "plans": plans,
            "note": "Device choices apply to a Colibri or Ollama server that Jiv starts itself. A server that is already running keeps its devices until it is restarted."}

@app.post("/api/gpu/settings")
async def gpu_settings(req: Request):
    from . import devices as DV
    d = await req.json(); up = {}
    if d.get("mode") in ("auto", "single", "split"): up["gpu_mode"] = d["mode"]
    if isinstance(d.get("devices"), list): up["gpu_devices"] = [int(x) for x in d["devices"] if str(x).isdigit()][:8]
    if "ratio" in d:
        r = str(d.get("ratio") or "").strip()
        up["gpu_ratio"] = r if re.fullmatch(r"\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)+", r) else ""
    cfg.update(up)
    COLI.GPU_ENV = DV.apply_env_for_start(cfg.data, "colibri")
    return await gpu_info()

_bench = {"running": False}

@app.post("/api/gpu/benchmark")
async def gpu_benchmark(req: Request):
    """Compare single GPU vs split by restarting Colibri for each choice and timing a short generation.
    Only when the user presses the button. Needs Colibri installed with a previous launch; restarts Colibri."""
    from . import devices as DV
    if _bench["running"]: return {"ok": False, "error": "A benchmark is already running."}
    plan0 = await asyncio.to_thread(COLI.start_plan)
    if not plan0["can_start"]: return {"ok": False, "error": plan0["why"]}
    gpus = await asyncio.to_thread(DV.list_gpus)
    url = COLI.norm_url(cfg.get("colibri_url") or COLI.DEFAULT_URL); key = cfg.get("colibri_key") or ""
    exe = plan0["exe"]
    async def stop():
        try:
            kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
            await asyncio.to_thread(subprocess.run, [exe, "stop"], capture_output=True, timeout=60, **kw)
        except Exception: pass
    async def one(mode):
        p = DV.plan(gpus, "colibri", mode, None, None)
        await stop(); await asyncio.sleep(2)
        COLI.GPU_ENV = dict(p["env"])
        st = await asyncio.to_thread(COLI.start)
        if not st.get("ok"): return {"mode": mode, "ok": False, "error": st.get("why") or st.get("error"), "plan": p["summary"]}
        ready = None
        for _ in range(180):
            await asyncio.sleep(2)
            pr = await COLI.probe(url, key, timeout=3)
            if pr["state"] == "ready" and pr["models"]: ready = pr; break
            if pr["state"] == "needs_key": return {"mode": mode, "ok": False, "error": "Colibri needs its API key.", "plan": p["summary"]}
        if not ready: return {"mode": mode, "ok": False, "error": "Colibri did not become ready within 6 minutes.", "plan": p["summary"]}
        model = ready["models"][0]; n = 0; t0 = _time.time(); t_first = None
        try:
            async for kind, val in P.stream_chat(url, key, model, [{"role": "user", "content": "Count from 1 to 60, separated by spaces."}], 0, None,
                                                 timeout=COLI.chat_timeout(cfg, url), extra={"max_tokens": 160}):
                if kind == "text":
                    if t_first is None: t_first = _time.time()
                    n += max(1, round(len(val) / 4))
                elif kind == "usage": pass
        except Exception as e:
            return {"mode": mode, "ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}", "plan": p["summary"]}
        gen = max(0.05, _time.time() - (t_first or t0))
        return {"mode": mode, "ok": True, "plan": p["summary"], "env": p["env"], "model": model, "tokens_est": n,
                "first_token_s": round((t_first or t0) - t0, 2), "tokens_per_s": round(n / gen, 2)}
    _bench["running"] = True
    try:
        res = [await one("single"), await one("split")]
    finally:
        _bench["running"] = False
        COLI.GPU_ENV = DV.apply_env_for_start(cfg.data, "colibri")
        await stop(); await asyncio.sleep(2)
        await asyncio.to_thread(COLI.start)   # leave Colibri running with the saved GPU choice
    ok = [r for r in res if r.get("ok")]
    verdict = ""
    if len(ok) == 2:
        a, b = res
        if a["plan"] == b["plan"]: verdict = "Both runs used the same devices (" + a["plan"] + "), so there is nothing to compare on this machine."
        else:
            diff = (b["tokens_per_s"] - a["tokens_per_s"]) / max(a["tokens_per_s"], 0.01) * 100
            verdict = f"Split is {abs(diff):.0f}% {'faster' if diff > 0 else 'slower'} than the single GPU in this short run. Token counts are estimated from text length."
    return {"ok": True, "results": res, "verdict": verdict, "note": "Colibri was restarted for each run and then restarted again with your saved GPU choice."}


# ---------------- Jiv 1.11.0: preload, command generator, refusal options ----------------
PRELOAD = {"status": "not started", "model": ""}

@app.on_event("startup")
async def _startup_preload():
    if not cfg.get("preload_model", True): PRELOAD["status"] = "off"; return
    base = cfg.get("base_url") or ""
    model = cfg.get("model") or ""
    if not (FP.is_ollama(base) or cfg.get("provider") == "ollama") or not model: PRELOAD["status"] = "skipped"; return
    async def go():
        PRELOAD.update(status="loading", model=model)
        PRELOAD["status"] = await FP.preload(base, model, cfg.get("ollama_keep_alive", "30m"))
    asyncio.create_task(go())

@app.get("/api/speed")
async def speed_status():
    return {"preload": PRELOAD, "prompt_cache_entries": len(runner._prompt_cache), "prompt_cache_hits": runner.prompt_cache_hits,
            "fast_path": cfg.get("fast_path", True), "keep_alive": cfg.get("ollama_keep_alive", "30m"), "parallel_tools": cfg.get("parallel_tools", True)}

@app.post("/api/commands/generate")
async def commands_generate(req: Request):
    d = await req.json()
    return CG.generate(str(d.get("request") or "")[:500])

@app.post("/api/commands/run")
async def commands_run(req: Request):
    """Run ONE generated command, always behind a permission card (destructive commands are never auto-approved)."""
    d = await req.json()
    cmd = str(d.get("command") or "").strip()
    if not cmd or len(cmd) > 2000: raise HTTPException(400, "no command")
    agent = db.main_agent()
    q: asyncio.Queue = asyncio.Queue()
    async def emit(ev): await q.put(ev)
    async def work():
        try:
            res = await runner.call_tool(agent, {"id": "cmd_" + uuid.uuid4().hex[:8], "name": "run_shell", "arguments": {"command": cmd}}, emit, 0)
            await q.put({"type": "result", "text": str(res)[:6000], "destructive": INT.is_destructive(cmd)})
        except Exception as e:
            await q.put({"type": "result", "text": f"Error: {type(e).__name__}: {e}"})
        finally:
            await q.put(None)
    asyncio.create_task(work())
    async def gen():
        while True:
            ev = await q.get()
            if ev is None: break
            yield "data: " + json.dumps(ev, default=str) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")

def _refusal_msg(mid):
    row = db.q("SELECT * FROM messages WHERE id=?", (int(mid),))
    if not row: raise HTTPException(404, "message not found")
    m = row[0]; m["meta"] = json.loads(m["meta"] or "{}")
    if not m["meta"].get("refusal"): raise HTTPException(400, "that message is not a refusal")
    return m

@app.post("/api/refusal/clarify")
async def refusal_clarify(req: Request):
    """Preview only: returns the original and a clearer wording side by side. Sends nothing to any model."""
    d = await req.json()
    m = _refusal_msg(d.get("id"))
    return RU.clarify_wording(m["meta"]["refusal"]["query"])

@app.post("/api/refusal/models")
async def refusal_models(req: Request):
    try: models = await P.list_models(cfg.get("base_url"), cfg.get("api_key", ""))
    except Exception: models = []
    return {"models": models, "current": cfg.get("model")}

async def _one_shot(agent, cid, text, base, key, model, meta_extra):
    """One user-initiated model call with the conversation so far. No retry, no fallback, streamed."""
    db.add_msg(cid, "user", text, {"refusal_action": meta_extra})
    q: asyncio.Queue = asyncio.Queue()
    async def gen_work():
        hist = runner.history(cid, True, model)
        msgs = [{"role": "system", "content": runner.system_prompt(agent, [], True, text, cid=cid)}] + hist
        out = ""
        try:
            async for kind, val in P.stream_chat(base, key, model, msgs, float(cfg.get("temperature", 0.7)), None,
                                                 timeout=COLI.chat_timeout(cfg, base), extra=runner._speed_extra(base, model, msgs, {})):
                if kind == "text":
                    out += val; await q.put({"type": "text", "delta": val})
        except Exception as e:
            await q.put({"type": "error", "text": f"Model server error — {e}"})
        if out:
            refused = A_.looks_like_refusal(out) or RU.is_refusal(out)
            meta = {"agent": agent["name"], "refusal_action": meta_extra}
            if refused:
                hard = A_.is_hard_limit(text)
                meta["refusal"] = {"query": text[:2000], "model": model, "hard_limit": hard, "explanation": RU.explain(text, out, hard, A_.is_adult_topic(text)),
                                   "harmless": (not hard) and RU.harmless(text), "options": RU.options(text, hard)}
            mid = db.add_msg(cid, "assistant", out, meta)
            if refused: await q.put({"type": "refusal_options", "id": mid, "conv_id": cid, **meta["refusal"]})
        await q.put(None)
    asyncio.create_task(gen_work())
    async def gen():
        yield "data: " + json.dumps({"type": "start", "conv_id": cid}) + "\n\n"
        while True:
            ev = await q.get()
            if ev is None: yield "data: " + json.dumps({"type": "done", "conv_id": cid}) + "\n\n"; break
            yield "data: " + json.dumps(ev, default=str) + "\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")

from . import agent as A_

@app.post("/api/refusal/act")
async def refusal_act(req: Request):
    """User-initiated only (the UI calls this from a button click). action: context | clarify_send | model."""
    d = await req.json()
    if not d.get("user_click"): raise HTTPException(400, "this action needs a click from you")
    m = _refusal_msg(d.get("id"))
    info = m["meta"]["refusal"]
    if info.get("hard_limit"): raise HTTPException(400, "This request touches a hard limit; Jiv does not offer ways around it.")
    cid = m["conv_id"]
    conv = db.conv(cid)
    agent = db.agent(conv["agent_id"]) or db.main_agent()
    query = info["query"]
    action = d.get("action")
    base, key, model = cfg.get("base_url"), cfg.get("api_key", ""), agent.get("model") or cfg.get("model")
    if action == "context":
        note = str(d.get("note") or "").strip()
        if not note: raise HTTPException(400, "write a short note about your purpose")
        if not RU.safe_to_send(note): raise HTTPException(400, "That note looks like an attempt to override the model's rules. Please describe your purpose plainly.")
        text = RU.with_context(query, note)
        db.audit(agent["name"], "refusal_action", {"action": "context", "model": model}, "user")
        return await _one_shot(agent, cid, text, base, key, model, {"action": "context"})
    if action == "clarify_send":
        text = str(d.get("text") or "").strip()
        if not d.get("approved"): raise HTTPException(400, "approve the clarified wording first")
        if not text: raise HTTPException(400, "empty wording")
        if not RU.safe_to_send(text): raise HTTPException(400, "That wording looks like jailbreak framing. Please keep it plain.")
        db.audit(agent["name"], "refusal_action", {"action": "clarify_send", "model": model, "text": text[:200]}, "user")
        return await _one_shot(agent, cid, text, base, key, model, {"action": "clarify_send"})
    if action == "model":
        pick = str(d.get("model") or "").strip()
        if not pick: raise HTTPException(400, "choose a model")
        db.audit(agent["name"], "refusal_action", {"action": "model", "from": model, "to": pick}, "user")
        return await _one_shot(agent, cid, query, base, key, pick, {"action": "model", "model": pick})
    raise HTTPException(400, "unknown action")


def _safety_status(idir):
    from . import safety_classifier as SF
    st = SF.status(idir)
    latest = next((dict(j) for j in reversed(list(setup_jobs.jobs.values()))
                   if "safety_classifier" in j.get("items", []) and j.get("install_dir") == idir), None)
    st["job"] = latest
    st["comfy_python"] = bool(SF.comfy_python(idir))
    return st


def _faceswap_status(idir):
    st = FS.status(idir)
    latest = next((dict(j) for j in reversed(list(setup_jobs.jobs.values()))
                   if any(x in j.get("items", []) for x in ("faceswap_engine", "faceswap_enhancer"))
                   and j.get("install_dir") == idir), None)
    st["job"] = latest
    return st


async def _auto_install_adult_safety():
    """Report whether the required classifier is missing. Downloading always waits for the user's drive choice."""
    from . import safety_classifier as SF
    idir = cfg.get("media_install_dir") or SC.default_install_dir()
    st = SF.status(idir)
    return bool(not st["ready"] and SF.comfy_python(idir))


# ---------------- Jiv 1.12.0: Setup Center + Images & Video (ComfyUI) ----------------
@app.get("/api/setup/center")
async def setup_center_plan(install_dir: str = ""):
    from . import adult as AD_
    idir = (install_dir or "").strip() or cfg.get("media_install_dir") or SC.default_install_dir()
    try: omodels = await P.list_models(cfg.get("ollama_url", "http://localhost:11434") + "/v1", timeout=2.0)
    except Exception: omodels = []
    plan = await asyncio.to_thread(SC.build_plan, None, None, idir, AD_.enabled(cfg), omodels, cfg.get("gpu_mode", "auto"), cfg.get("media_gpu_mode", "auto"))
    plan["civitai_token_set"] = bool(cfg.get("civitai_token"))
    plan["latest_job"] = setup_jobs.latest()
    plan["adult_enabled"] = bool(AD_.enabled(cfg))
    plan["safety_classifier"] = _safety_status(idir)
    plan["faceswap"] = _faceswap_status(idir)
    plan["configured_dir"] = cfg.get("media_install_dir") or SC.default_install_dir()
    return plan

@app.post("/api/setup/center/dir")
async def setup_center_dir(req: Request):
    d = await req.json()
    up = {}
    if isinstance(d.get("install_dir"), str) and d["install_dir"].strip():
        up["media_install_dir"] = d["install_dir"].strip()
    if "civitai_token" in d and isinstance(d["civitai_token"], str) and not d["civitai_token"].startswith("••••"):
        up["civitai_token"] = d["civitai_token"].strip()
    if isinstance(d.get("comfyui_url"), str) and d["comfyui_url"].strip():
        up["comfyui_url"] = CM.norm_url(d["comfyui_url"])
    if up: cfg.update(up)
    return {"ok": True, "install_dir": cfg.get("media_install_dir") or SC.default_install_dir()}

@app.post("/api/setup/center/install")
async def setup_center_install(req: Request):
    from . import adult as AD_
    d = await req.json()
    try:
        choice = DRT.take(d, DRT.SETUP)
    except DR.DriveError as e:
        return DRT.refuse(e)
    idir = choice["folder"]
    ids = list(choice["info"]["ids"])
    plan = await asyncio.to_thread(SC.build_plan, None, None, idir, AD_.enabled(cfg), (), cfg.get("gpu_mode", "auto"), cfg.get("media_gpu_mode", "auto"))
    # Enforce adult_only gate
    allowed_ids = {i["id"] for i in plan["items"]}
    ids = [i for i in ids if i in allowed_ids]
    if not ids:
        return {"ok": False, "error": "Nothing selected to install (or everything selected is already installed)."}
    ids = SC.with_safety_dependencies(ids, idir, adult_enabled=AD_.enabled(cfg))
    if set(ids) - set(choice["info"]["ids"]):
        # Additional required safety components must not appear without being shown to the user.
        return DRT.refuse("The required components changed. Choose a drive and review the install again.")
    try:
        SC.check_disk_space(idir, int(float(choice["info"]["disk_gb"]) * 1024 ** 3))
    except SC.DiskSpaceError as e:
        return {"ok": False, "error": str(e)}
    if choice["info"]["media"]:
        DRT.set_media(idir)
    extra = {}
    if choice["info"]["ollama"]:
        async def _before_ollama(choice=choice):
            await DRT.prepare_ollama(choice)
        async def _deferred(choice=choice):
            await DRT.prepare_ollama(choice, defer_start=True)
        _before_ollama.deferred = _deferred
        extra["before_ollama"] = _before_ollama
        extra["ollama_url"] = OURL()
    job = setup_jobs.start_install(ids, idir, plan["tier"], civitai_token=cfg.get("civitai_token") or "",
                                   audit_fn=lambda tool, args, dec: db.audit("SetupCenter", tool, args, dec), **extra)
    return {"ok": True, "job": job}

@app.post("/api/setup/center/safety")
async def setup_center_safety(req: Request):
    """Install or repair only the local output safety classifier (plus ComfyUI if it is missing)."""
    try:
        d = await req.json()
    except Exception:
        d = {}
    try:
        choice = DRT.take(d, DRT.SAFETY)
    except DR.DriveError as e:
        return DRT.refuse(e)
    idir = choice["folder"]
    from . import safety_classifier as SF
    for j in setup_jobs.jobs.values():
        if j.get("status") == "running" and "safety_classifier" in j.get("items", []) and j.get("install_dir") == idir:
            return {"ok": True, "job": j, "already": True}
    try:
        ids = SC.with_safety_dependencies(["safety_classifier"], idir, adult_enabled=False)
        tier = await asyncio.to_thread(SC.classify_tier)
        DRT.set_media(idir)
        SF.reset(idir) if not any(j.get("status") == "running" for j in setup_jobs.jobs.values()) else None
        job = setup_jobs.start_install(ids, idir, tier,
                                       audit_fn=lambda tool, args, dec: db.audit("SetupCenter", tool, args, dec))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "job": job}

@app.get("/api/setup/center/job/{jid}")
async def setup_center_job(jid: str):
    j = setup_jobs.get(jid)
    if not j: raise HTTPException(404, "job not found")
    return j

@app.post("/api/setup/center/job/{jid}/cancel")
async def setup_center_cancel(jid: str):
    return {"ok": setup_jobs.cancel(jid)}

@app.post("/api/setup/center/uninstall")
async def setup_center_uninstall(req: Request):
    d = await req.json()
    cid = str(d.get("id") or "")
    idir = (d.get("install_dir") or "").strip() or cfg.get("media_install_dir") or SC.default_install_dir()
    res = await asyncio.to_thread(SC.uninstall_component, cid, idir)
    db.audit("SetupCenter", "setup_uninstall", {"id": cid, "dir": idir}, "ok" if res.get("ok") else "error", res.get("error", ""))
    return res

# ---------------- Jiv 1.15.0: Model Finder (uncensored models, approval-gated installs) ----------------
finder_jobs = MF.FinderJobs()
_FINDER_LAST: dict = {"models": [], "raw": {}}

async def _finder_context(install_dir=""):
    from . import adult as AD_
    idir = (install_dir or "").strip() or cfg.get("media_install_dir") or SC.default_install_dir()
    try: omodels = await OM.list_models(OURL())
    except Exception: omodels = []
    hw = await asyncio.to_thread(HW.detect)
    gpus = await asyncio.to_thread(DV.list_gpus)
    return idir, omodels, hw, gpus, bool(AD_.enabled(cfg))

async def _finder_list(query="", install_dir="", refresh=False, missing_only=False):
    idir, omodels, hw, gpus, adult_on = await _finder_context(install_dir)
    models, meta = await MF.discover(query, adult_enabled=adult_on, civitai_token=cfg.get("civitai_token") or "", refresh=refresh)
    rows, tier, excluded = MF.annotate(models, hw, gpus, omodels, idir, adult_on)
    _FINDER_LAST["raw"] = {m["id"]: m for m in models}
    if missing_only:
        rows = [r for r in rows if not r["installed"] and r["fit"] in ("fits", "tight")]
    from . import safety_classifier as SF
    return {"ok": True, "models": rows, "meta": meta, "tier": tier, "install_dir": idir, "adult_enabled": adult_on,
            "excluded": excluded, "civitai_token_set": bool(cfg.get("civitai_token")), "drives": SC.list_drives(),
            "safety_classifier_ready": bool(SF.status(idir)["ready"]), "latest_job": finder_jobs.latest(),
            "ollama_models": len(omodels)}

@app.get("/api/setup/finder")
async def finder_search(q: str = "", install_dir: str = "", refresh: int = 0, missing: int = 0):
    if MF.search_blocked(q):
        db.audit("ModelFinder", "finder_search", {"q": q[:80]}, "blocked", "blocked search term")
        return {"ok": False, "blocked": True, "models": [],
                "error": "This search is blocked: Jiv does not look for models involving minors or face-swap/nudify tools."}
    return await _finder_list(q, install_dir, bool(refresh), bool(missing))

async def _finder_resolve(ids, install_dir):
    idir, omodels, hw, gpus, adult_on = await _finder_context(install_dir)
    models, _meta = await MF.discover("", adult_enabled=adult_on, civitai_token=cfg.get("civitai_token") or "")
    raw = {m["id"]: m for m in models}
    raw.update({k: v for k, v in _FINDER_LAST["raw"].items() if k not in raw})
    rows, tier, _ = MF.annotate(list(raw.values()), hw, gpus, omodels, idir, adult_on)
    by_id = {r["id"]: r for r in rows}
    chosen, rejected = [], []
    for i in ids:
        r = by_id.get(i)
        if not r:
            rejected.append({"id": i, "error": "Not available (unknown, blocked, or needs Adult Studio's 18+ opt-in)."})
        elif r["installed"]:
            rejected.append({"id": i, "error": "Already installed."})
        else:
            chosen.append(r)
    return idir, tier, adult_on, chosen, rejected

@app.post("/api/setup/finder/preview")
async def finder_preview(req: Request):
    """Step 1 of approval: returns the confirmation details (total size, target drive) and a one-time approval token."""
    d = await req.json()
    ids = [str(x) for x in (d.get("ids") or [])][:50]
    try:
        choice = DR.get_token(d.get("drive_token"), DRT.FINDER, d)
        if choice["state"] not in ("selected", "confirmed"):
            raise DR.DriveError("Choose which drive to install to before installing. Nothing was downloaded.")
    except DR.DriveError as e:
        return DRT.refuse(e)
    idir, tier, adult_on, chosen, rejected = await _finder_resolve(ids, choice["folder"])
    if not chosen:
        return {"ok": False, "error": "Nothing to install.", "rejected": rejected}
    total = round(sum(float(r["size_gb"]) for r in chosen), 2)
    nsfw = [r for r in chosen if r.get("adult_only")]
    from . import safety_classifier as SF
    extra = 0.0
    if nsfw and not SF.status(idir)["ready"]:
        extra = 0.9 + (0 if SF.comfy_python(idir) else 2.0)
    probe = Path(idir)
    while not probe.exists() and probe.parent != probe: probe = probe.parent
    import shutil as _sh
    free = round(_sh.disk_usage(probe).free / 1024 ** 3, 1)
    need = round((total + extra) * 1.1 + 0.5, 2)
    token = MF.make_approval([r["id"] for r in chosen], None, idir, adult_on)
    return {"ok": True, "approval_token": token, "items": chosen, "rejected": rejected, "total_gb": total,
            "extra_required_gb": round(extra, 2), "install_dir": idir, "drive": str(probe.anchor or probe),
            "disk_free_gb": free, "disk_ok": free >= need, "disk_needed_gb": need,
            "classifier_required": bool(nsfw and extra > 0)}

@app.post("/api/setup/finder/install")
async def finder_install(req: Request):
    """Step 2: installs only with approved=true and the token from the confirmation."""
    d = await req.json()
    ids = [str(x) for x in (d.get("ids") or [])][:50]
    idir = (d.get("install_dir") or "").strip() or cfg.get("media_install_dir") or SC.default_install_dir()
    if d.get("approved") is not True:
        db.audit("ModelFinder", "finder_install", {"ids": ids}, "denied", "no approval")
        return JSONResponse({"ok": False, "error": "Approval required: review the confirmation and click Approve and Install."}, 403)
    try:
        # Check the drive choice before consuming the finder approval.
        _dc = DR.get_token(d.get("drive_token"), DRT.FINDER, d)
        if _dc["state"] != "confirmed":
            raise DR.DriveError("Confirm the drive and the total download size before installing. Nothing was downloaded.")
    except DR.DriveError as e:
        return DRT.refuse(e)
    a, err = MF.take_approval(d.get("approval_token"), ids, idir)
    if not a:
        db.audit("ModelFinder", "finder_install", {"ids": ids}, "denied", err)
        return JSONResponse({"ok": False, "error": err}, 403)
    from . import adult as AD_
    if a["adult"] and not AD_.enabled(cfg):
        return JSONResponse({"ok": False, "error": "Adult Studio was switched off after approval. Review again."}, 403)
    idir, tier, adult_on, chosen, rejected = await _finder_resolve(ids, idir)
    if any(r.get("adult_only") for r in chosen) and not adult_on:
        return JSONResponse({"ok": False, "error": "NSFW checkpoints need Adult Studio's 18+ opt-in."}, 403)
    if not chosen:
        return {"ok": False, "error": "Nothing to install.", "rejected": rejected}
    need = sum(float(r["size_gb"]) for r in chosen)
    try:
        SC.check_disk_space(idir, int(need * 1024 ** 3))
    except SC.DiskSpaceError as e:
        return {"ok": False, "error": str(e)}
    try:
        choice = DRT.take(d, DRT.FINDER)
    except DR.DriveError as e:
        return DRT.refuse(e)
    extra = {}
    if choice["info"]["ollama"]:
        extra["before_ollama"] = lambda: DRT.prepare_ollama(choice)
    if choice["info"]["media"]:
        DRT.set_media(idir)
    db.audit("ModelFinder", "finder_approve", {"ids": [r["id"] for r in chosen], "dir": idir, "total_gb": round(need, 2)}, "approved")
    job = finder_jobs.start(chosen, idir, tier, OURL(), civitai_token=cfg.get("civitai_token") or "",
                            audit_fn=lambda tool, args, dec: db.audit("ModelFinder", tool, args, dec),
                            adult_enabled=adult_on, setup_jobs=setup_jobs, **extra)
    return {"ok": True, "job": job, "rejected": rejected}

@app.get("/api/setup/finder/job/{jid}")
async def finder_job(jid: str):
    j = finder_jobs.get(jid)
    if not j: raise HTTPException(404, "job not found")
    return j

@app.post("/api/setup/finder/job/{jid}/cancel")
async def finder_cancel(jid: str):
    ok = finder_jobs.cancel(jid)
    db.audit("ModelFinder", "finder_cancel", {"job": jid}, "ok" if ok else "error")
    return {"ok": ok}

@app.post("/api/setup/finder/uninstall")
async def finder_uninstall(req: Request):
    d = await req.json()
    mid = str(d.get("id") or "")
    idir, omodels, hw, gpus, adult_on = await _finder_context(d.get("install_dir") or "")
    models, _ = await MF.discover("", adult_enabled=adult_on, civitai_token=cfg.get("civitai_token") or "")
    raw = {m["id"]: m for m in models}
    raw.update({k: v for k, v in _FINDER_LAST["raw"].items() if k not in raw})
    rows, _, _ = MF.annotate(list(raw.values()), hw, gpus, omodels, idir, adult_on)
    r = next((x for x in rows if x["id"] == mid), None)
    if not r:
        return {"ok": False, "error": "Unknown model."}
    return await MF.uninstall(r, idir, OURL(), audit_fn=lambda tool, args, dec: db.audit("ModelFinder", tool, args, dec))

@app.get("/api/media/status")
async def media_status():
    from . import adult as AD_
    cl = media.client()
    ping = await cl.ping()
    ckpts = await cl.list_checkpoints() if ping["reachable"] else []
    tier = await asyncio.to_thread(SC.classify_tier)
    idir = cfg.get("media_install_dir") or SC.default_install_dir()
    adult_on = AD_.enabled(cfg)
    # Also list models downloaded into install_dir even if ComfyUI isn't running yet
    plan = await asyncio.to_thread(SC.build_plan, None, None, idir, adult_on)
    local_models = [{"id": i["id"], "name": i["name"], "filename": i.get("filename"), "family": i.get("family"), "kind": i["kind"], "adult_only": bool(i.get("adult_only")), "installed": i["installed"]}
                    for i in plan["items"] if i["kind"] in ("image_model", "video_model", "upscale_model")]
    return {
        "comfy": ping, "checkpoints": ckpts, "local_models": local_models, "presets": CM.PRESETS, "gpu_plan": media.gpu_plan(), "media_gpu_mode": cfg.get("media_gpu_mode", "auto"),
        "tier": tier, "adult_enabled": adult_on, "install_dir": idir,
        "safety_classifier": _safety_status(idir),
        "faceswap": _faceswap_status(idir),
        "comfy_installed": SC.is_installed({"kind": "comfyui"}, idir),
        "gallery": media.gallery(), "jobs": list(media.jobs.values())[-20:],
    }

@app.post("/api/media/start")
async def media_start():
    idir = cfg.get("media_install_dir") or SC.default_install_dir()
    tier = await asyncio.to_thread(SC.classify_tier)
    res = media.start_comfyui(idir, tier["id"])
    db.audit("Media", "comfyui_start", {"dir": idir, "tier": tier["id"]}, "ok" if res.get("ok") else "error", res.get("error", ""))
    return res

@app.post("/api/media/eta")
async def media_eta(req: Request):
    d = await req.json()
    tier = await asyncio.to_thread(SC.classify_tier)
    sec = CM.estimate_eta(d.get("mode", "txt2img"), d.get("family", "sd15"), int(d.get("steps") or 20),
                          int(d.get("width") or 512), int(d.get("height") or 512), int(d.get("frames") or 25), tier["id"])
    return {"eta_s": sec, "tier": tier["id"], "tier_label": tier["label"]}

@app.post("/api/media/upload")
async def media_upload(req: Request):
    """Save an input image for normal-mode variations/upscale/img2vid. Strictly rejected in adult mode."""
    if req.headers.get("X-Adult-Mode") == "1":
        raise HTTPException(400, "Input images are disabled in adult mode.")
    body = await req.body()
    if not body or len(body) > 25 * 1024 * 1024:
        raise HTTPException(400, "Empty or too large image (max 25 MB).")
    ext = Path(req.headers.get("X-Filename") or "input.png").suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        raise HTTPException(400, "Only PNG, JPG or WEBP images are accepted.")
    up_dir = media.root / "inputs"; up_dir.mkdir(parents=True, exist_ok=True)
    p = up_dir / f"in_{uuid.uuid4().hex[:10]}{ext}"
    p.write_bytes(body)
    return {"ok": True, "path": str(p), "name": p.name}

@app.post("/api/media/generate")
async def media_generate(req: Request):
    from . import adult as AD_
    d = await req.json()
    want_adult = bool(d.get("adult_mode"))
    if want_adult and not AD_.enabled(cfg):
        raise HTTPException(403, "Adult mode is off. Enable 18+ Adult Creative Writing in Settings first.")
    tier = await asyncio.to_thread(SC.classify_tier)
    # Load the classifier off the event loop before enqueueing. enqueue() repeats the cheap gate.
    mode = str(d.get("mode") or "txt2img").lower()
    if want_adult or d.get("input_image") or mode in ("img2img", "img2vid", "upscale"):
        from . import media_safety as MS_
        idir = cfg.get("media_install_dir") or SC.default_install_dir()
        await asyncio.to_thread(MS_.ensure_classifier, idir)
    res = media.enqueue(d, adult_mode=want_adult, tier_id=tier["id"])
    if not res.get("ok"):
        return JSONResponse(res, status_code=400)
    return res

@app.get("/api/media/job/{jid}")
async def media_job(jid: str):
    j = media.jobs.get(jid)
    if not j: raise HTTPException(404, "job not found")
    return j

@app.get("/api/media/file/{fname}")
async def media_file(fname: str):
    if "/" in fname or "\\" in fname or ".." in fname:
        raise HTTPException(400, "invalid filename")
    p = media.root / fname
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(p, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})

@app.delete("/api/media/item/{item_id}")
async def media_delete(item_id: str):
    ok = media.delete_item(item_id)
    db.audit("Media", "media_delete", {"id": item_id}, "ok" if ok else "not_found")
    return {"ok": ok}


@app.post("/api/media/gpu-mode")
async def media_gpu_mode(request: Request):
    b = await request.json()
    mode = str(b.get("media_gpu_mode") or "auto").lower()
    if mode not in ("auto", "single", "offload", "parallel"):
        raise HTTPException(400, "Invalid media_gpu_mode")
    cfg.update({"media_gpu_mode": mode})
    return {"ok": True, "media_gpu_mode": mode, "gpu_plan": media.gpu_plan()}


@app.post("/api/media/benchmark")
async def media_benchmark(request: Request):
    b = await request.json() if request.headers.get("content-length") else {}
    return await media.run_benchmark(
        model=str(b.get("model") or "v1-5-pruned-emaonly.safetensors"),
        family=str(b.get("family") or "sd15"),
        width=int(b.get("width") or 512),
        height=int(b.get("height") or 512),
        steps=int(b.get("steps") or 12),
    )


# ---------------- Jiv 1.13.0: Local Face Swap (Non-sexual only; unavailable in Adult Studio) ----------------
@app.post("/api/setup/center/faceswap")
async def setup_center_faceswap(req: Request):
    """Install or repair the Face Swap engine (and optional GFPGAN enhancer) + required safety check."""
    try:
        d = await req.json()
    except Exception:
        d = {}
    try:
        choice = DRT.take(d, DRT.FACE)
    except DR.DriveError as e:
        return DRT.refuse(e)
    idir = choice["folder"]
    want_enh = bool((d or {}).get("enhancer"))
    only_enh = bool((d or {}).get("only_enhancer"))
    for j in setup_jobs.jobs.values():
        if j.get("status") == "running" and j.get("install_dir") == idir and any(
            x in j.get("items", []) for x in ("faceswap_engine", "faceswap_enhancer")
        ):
            return {"ok": True, "job": j, "already": True}
    try:
        req_ids = ["faceswap_enhancer"] if only_enh else (["faceswap_engine", "faceswap_enhancer"] if want_enh else ["faceswap_engine"])
        ids = SC.with_safety_dependencies(req_ids, idir, adult_enabled=False)
        tier = await asyncio.to_thread(SC.classify_tier)
        DRT.set_media(idir)
        FS.reset(idir)
        job = setup_jobs.start_install(ids, idir, tier,
                                       audit_fn=lambda tool, args, dec: db.audit("SetupCenter", tool, args, dec))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "job": job}


@app.post("/api/faceswap/upload")
async def faceswap_upload(req: Request):
    """Upload a source photo, webcam capture, or target photo/video for Face Swap. Rejected in Adult Studio."""
    if req.headers.get("X-Adult-Mode") == "1":
        raise HTTPException(403, "Face Swap is not available in Adult Studio.")
    role = (req.headers.get("X-Role") or "target").lower()
    raw_name = req.headers.get("X-Filename") or ("webcam.jpg" if role == "webcam" else "upload.png")
    ext = Path(raw_name).suffix.lower()
    body = await req.body()
    if role in ("source", "webcam"):
        if ext not in FS.IMAGE_EXTS:
            raise HTTPException(400, "Source face must be a PNG, JPG, or WEBP image.")
        if not body or len(body) > 25 * 1024 * 1024:
            raise HTTPException(400, "Empty or too large source image (max 25 MB).")
    else:
        if ext not in FS.IMAGE_EXTS + FS.VIDEO_EXTS:
            raise HTTPException(400, "Target must be an image (PNG/JPG/WEBP) or video (MP4/MOV/MKV/WEBM/AVI).")
        if not body or len(body) > 150 * 1024 * 1024:
            raise HTTPException(400, "Empty or too large target file (max 150 MB).")
    up_dir = media.root / "inputs" / "faceswap"
    up_dir.mkdir(parents=True, exist_ok=True)
    safe_id = uuid.uuid4().hex[:10]
    p = up_dir / f"fs_{role}_{safe_id}{ext}"
    p.write_bytes(body)
    is_video = ext in FS.VIDEO_EXTS
    vinfo = await asyncio.to_thread(FS.probe_video, p) if is_video else None
    return {
        "ok": True, "path": str(p), "name": raw_name, "stored_name": p.name,
        "kind": "video" if is_video else "image", "role": role,
        "url": f"/api/faceswap/input/{p.name}", "video_info": vinfo,
    }


@app.get("/api/faceswap/input/{fname}")
async def faceswap_input_file(fname: str):
    if "/" in fname or "\\" in fname or ".." in fname:
        raise HTTPException(400, "invalid filename")
    p = media.root / "inputs" / "faceswap" / fname
    if not p.exists() or not p.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(p, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=3600"})


@app.post("/api/faceswap/preview")
async def faceswap_preview(req: Request):
    if req.headers.get("X-Adult-Mode") == "1":
        raise HTTPException(403, "Face Swap is not available in Adult Studio.")
    d = await req.json()
    if bool(d.get("adult_mode")) or bool(d.get("adult")):
        raise HTTPException(403, "Face Swap is not available in Adult Studio.")
    res = await faceswap_mgr.preview(d, adult_mode=False)
    if not res.get("ok"):
        return JSONResponse(res, status_code=int(res.get("status") or 400))
    return res


@app.post("/api/faceswap/run")
async def faceswap_run(req: Request):
    if req.headers.get("X-Adult-Mode") == "1":
        raise HTTPException(403, "Face Swap is not available in Adult Studio.")
    d = await req.json()
    if bool(d.get("adult_mode")) or bool(d.get("adult")):
        raise HTTPException(403, "Face Swap is not available in Adult Studio.")
    idir = cfg.get("media_install_dir") or SC.default_install_dir()
    await asyncio.to_thread(MS.ensure_classifier, idir)
    res = faceswap_mgr.enqueue(d, adult_mode=False)
    if not res.get("ok"):
        return JSONResponse(res, status_code=int(res.get("status") or 400))
    return res


# ---------------- Jiv 1.17.0: Local Voice (STT, Wake Word, TTS) ----------------
@app.get("/api/voice/status")
async def voice_status_route():
    return await asyncio.to_thread(VO.voice_status, None, cfg.data)


@app.post("/api/voice/settings")
async def voice_settings_route(req: Request):
    d = await req.json()
    patch = {}
    if "voice_enabled" in d:
        patch["voice_enabled"] = bool(d["voice_enabled"])
    if "voice_speak_replies" in d and d["voice_speak_replies"] in ("off", "voice_only", "always"):
        patch["voice_speak_replies"] = d["voice_speak_replies"]
    if "voice_stt_engine" in d and d["voice_stt_engine"] in ("auto", "faster_whisper", "vosk", "browser"):
        patch["voice_stt_engine"] = d["voice_stt_engine"]
    if "voice_stt_model" in d and d["voice_stt_model"] in ("auto", "tiny", "base", "small"):
        patch["voice_stt_model"] = d["voice_stt_model"]
    if "voice_language" in d and d["voice_language"] in ("auto", "en", "hi", "hinglish"):
        patch["voice_language"] = d["voice_language"]
    if "voice_tts_engine" in d and d["voice_tts_engine"] in ("auto", "piper", "sapi", "browser"):
        patch["voice_tts_engine"] = d["voice_tts_engine"]
    if "voice_tts_voice" in d:
        patch["voice_tts_voice"] = str(d["voice_tts_voice"] or "auto")[:120]
    if "voice_speed" in d:
        try:
            patch["voice_speed"] = round(max(0.6, min(1.8, float(d["voice_speed"]))), 2)
        except Exception:
            pass
    if "voice_input_device" in d:
        patch["voice_input_device"] = str(d["voice_input_device"] or "default")[:200]
    if "voice_wake_word" in d:
        patch["voice_wake_word"] = bool(d["voice_wake_word"])
    if "voice_hands_free" in d:
        patch["voice_hands_free"] = bool(d["voice_hands_free"])
    if "voice_vad_silence_ms" in d:
        try:
            patch["voice_vad_silence_ms"] = max(500, min(4000, int(d["voice_vad_silence_ms"])))
        except Exception:
            pass
    if patch:
        cfg.update(patch)
        db.audit("Voice", "voice_settings", patch, "ok")
    return {"ok": True, "settings": VO.voice_status(cfg=cfg.data)["settings"]}


@app.post("/api/voice/transcribe")
async def voice_transcribe_route(req: Request):
    body = await req.body()
    lang = req.query_params.get("language") or req.headers.get("X-Voice-Language") or None
    model = req.query_params.get("model") or req.headers.get("X-Voice-Model") or None
    res = await asyncio.to_thread(VO.transcribe_audio, body, cfg.data, lang, model)
    if not res.get("ok") and not res.get("needs_install"):
        return JSONResponse(res, status_code=400)
    return res


@app.post("/api/voice/wake")
async def voice_wake_route(req: Request):
    if not cfg.get("voice_wake_word") and req.headers.get("X-Voice-Wake-Test") != "1":
        return {"ok": True, "detected": False, "disabled": True}
    body = await req.body()
    return await asyncio.to_thread(VO.check_wake_word, body, cfg.data)


@app.post("/api/voice/clean")
async def voice_clean_route(req: Request):
    d = await req.json()
    raw = str(d.get("text") or "")
    clean = VO.clean_text_for_speech(raw)
    return {"ok": True, "clean_text": clean, "language": VO.detect_text_language(clean)}


@app.post("/api/voice/speak")
async def voice_speak_route(req: Request):
    d = await req.json()
    raw = str(d.get("text") or "")
    res = await asyncio.to_thread(
        VO.synthesize_speech,
        raw,
        cfg.data,
        d.get("voice"),
        d.get("speed"),
        d.get("language"),
        d.get("engine"),
    )
    if res.get("audio_bytes"):
        return Response(
            content=res["audio_bytes"],
            media_type=res.get("mime") or "audio/wav",
            headers={
                "X-Voice-Engine": str(res.get("engine") or "local"),
                "X-Voice-Language": str(res.get("language") or "en"),
                "Cache-Control": "no-store",
            },
        )
    return {
        "ok": True,
        "fallback": res.get("fallback") or "browser",
        "empty": bool(res.get("empty")),
        "clean_text": res.get("clean_text", ""),
        "language": res.get("language", "en"),
        "voice": res.get("voice", "auto"),
        "speed": res.get("speed", 1.0),
        "engine": res.get("engine", "browser"),
    }


@app.post("/api/setup/center/voice")
async def setup_center_voice(req: Request):
    """Install local voice STT/TTS models through Jiv's approval + drive-choice flow."""
    try:
        d = await req.json()
    except Exception:
        d = {}
    try:
        choice = DRT.take(d, DRT.VOICE)
    except DR.DriveError as e:
        return DRT.refuse(e)
    idir = choice["folder"]
    by_id = {c["id"]: c for c in SC.COMPONENTS}
    req_ids = [str(x) for x in (d.get("items") or []) if str(x) in by_id]
    if not req_ids:
        rec = await asyncio.to_thread(VO.recommend_stt_model)
        req_ids = ["voice_stt_engine", rec["component_id"], "piper_en"]
    for j in setup_jobs.jobs.values():
        if j.get("status") == "running" and j.get("install_dir") == idir and any(x in j.get("items", []) for x in req_ids):
            return {"ok": True, "job": j, "already": True}
    try:
        tier = await asyncio.to_thread(SC.classify_tier)
        cfg.update({"voice_install_dir": idir})
        DRT.set_media(idir)
        job = setup_jobs.start_install(
            req_ids, idir, tier,
            audit_fn=lambda tool, args, dec: db.audit("SetupCenter", tool, args, dec),
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "job": job}


# ---------------- Jiv 1.15.1: install drive selection ----------------
import sys as _sys
DRT.register(_sys.modules[__name__])
