"""Jiv 1.15.1: HTTP routes and shared enforcement for the install-drive prompt."""
import asyncio, os, sys
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from . import drives as DR, ollama_location as OL

SETUP = "/api/setup/center/install"
SAFETY = "/api/setup/center/safety"
FACE = "/api/setup/center/faceswap"
VOICE = "/api/setup/center/voice"
FINDER = "/api/setup/finder/install"
PULL = "/api/ollama/pull"
OINSTALL = "/api/ollama/install"
LANG = "/api/languages/install"
ENDPOINTS = {SETUP, SAFETY, FACE, VOICE, FINDER, PULL, OINSTALL, LANG}
S = None


def adult():
    from . import adult as AD
    return bool(AD.enabled(S.cfg))


def _summary(items, *, ollama, media, ids=None, unknown=False, note=""):
    return {"items": items, "total_gb": round(sum(float(i["size_gb"]) for i in items), 2),
            "disk_gb": round(sum(float(i.get("disk_gb") or i["size_gb"]) for i in items), 2),
            "ollama": bool(ollama), "media": bool(media), "ids": ids or [], "unknown_size": bool(unknown), "note": note}


async def describe(endpoint, req, folder=""):
    endpoint = DR.clean_endpoint(endpoint)
    if endpoint not in ENDPOINTS:
        raise DR.DriveError("Unknown install type.")
    SC = S.SC
    folder = folder or S.cfg.get("media_install_dir") or SC.default_install_dir()
    by_id = {c["id"]: c for c in SC.COMPONENTS}
    try:
        installed_ollama = [m["name"] for m in await S.OM.list_models(S.OURL())] if endpoint in (SETUP, PULL) else []
    except Exception:
        installed_ollama = []

    if endpoint in (SETUP, SAFETY, FACE, VOICE):
        if endpoint == SETUP:
            ids = [str(x) for x in (req.get("items") or [])]
            if req.get("recommended") and not ids:
                plan = await asyncio.to_thread(SC.build_plan, None, None, folder, adult(), installed_ollama,
                                               S.cfg.get("gpu_mode", "auto"), S.cfg.get("media_gpu_mode", "auto"))
                ids = [i["id"] for i in plan["items"] if i["recommended"] and not i["installed"]]
            ids = [i for i in ids if i in by_id and (adult() or not by_id[i].get("adult_only"))]
            if adult() and not ids and req.get("recommended") and not SC.is_installed({"kind": "safety_classifier"}, folder):
                ids = ["safety_classifier"]
            ids = SC.with_safety_dependencies(ids, folder, adult_enabled=adult()) if ids else []
        elif endpoint == SAFETY:
            ids = SC.with_safety_dependencies(["safety_classifier"], folder, adult_enabled=False)
        elif endpoint == VOICE:
            ids = [str(x) for x in (req.get("items") or []) if str(x) in by_id]
            if not ids:
                from . import voice as VO
                rec = VO.recommend_stt_model()
                ids = ["voice_stt_engine", rec["component_id"], "piper_en"]
        else:
            req_ids = ["faceswap_enhancer"] if req.get("only_enhancer") else (
                ["faceswap_engine", "faceswap_enhancer"] if req.get("enhancer") else ["faceswap_engine"])
            ids = SC.with_safety_dependencies(req_ids, folder, adult_enabled=False)
        if not ids:
            raise DR.DriveError("Nothing selected to install (or everything selected is already installed).")
        items = []
        ol = media = False
        for i in ids:
            c = by_id.get(i)
            if not c:
                continue
            if endpoint == SETUP and SC.is_installed(c, folder, installed_ollama):
                # still count dependencies that the installer always reinstalls? The installer skips nothing explicitly,
                # but previously installed items requested by the user can be repaired. Count conservatively below.
                if i not in (req.get("items") or []):
                    continue
            items.append({"id": i, "name": c["name"], "size_gb": float(c["size_gb"]),
                          "disk_gb": float(c.get("extract_gb") or c["size_gb"])})
            if c["kind"] in ("engine", "ollama_model"):
                ol = True
            else:
                media = True
        return _summary(items, ollama=ol, media=media, ids=ids)

    if endpoint == FINDER:
        ids = [str(x) for x in (req.get("ids") or [])][:50]
        _, _, _, chosen, _ = await S._finder_resolve(ids, folder)
        if not chosen:
            raise DR.DriveError("Nothing to install.")
        items = [{"id": r["id"], "name": r["name"], "size_gb": float(r["size_gb"])} for r in chosen]
        from . import safety_classifier as SF
        if any(r.get("adult_only") for r in chosen) and not SF.status(folder)["ready"]:
            if not SF.comfy_python(folder):
                items.append({"id": "comfyui", "name": "ComfyUI (required)", "size_gb": 2.0, "disk_gb": 5.5})
            items.append({"id": "safety_classifier", "name": "Local safety check (required)", "size_gb": 0.9, "disk_gb": 1.2})
        return _summary(items, ollama=any(r["kind"] == "chat" for r in chosen),
                        media=any(r["kind"] != "chat" for r in chosen), ids=[r["id"] for r in chosen])

    if endpoint == PULL:
        model = str(req.get("model") or "").strip()
        if not model or any(ch in model for ch in ' "\n;&|'):
            raise DR.DriveError("Bad model name.")
        from . import model_finder as MF, models_catalog as MC
        if MF.blocked_reason(model):
            raise DR.DriveError("This model is blocked by Jiv's safety rules.")
        size = known_size(model)
        if size is None:
            size = await registry_size(model)
        unknown = size is None
        return _summary([{"id": model, "name": model, "size_gb": float(5.0 if unknown else size)}],
                        ollama=True, media=False, unknown=unknown,
                        note="The download size isn't published. Jiv is estimating 5 GB." if unknown else "")

    if endpoint == OINSTALL:
        method = req.get("method", "installer")
        note = ""
        if sys.platform != "win32" or method != "installer":
            note = ("This Ollama installer puts the Ollama program in its standard location. "
                    "Jiv stores Ollama's models in the folder you choose.")
        return _summary([{"id": "ollama", "name": "Ollama (local chat engine)", "size_gb": 0.8}],
                        ollama=True, media=False, note=note)

    if endpoint == LANG:
        lid = req.get("id")
        if lid not in S.LANG.RUNTIMES:
            raise DR.DriveError("Unknown language.")
        note = ("winget will be asked to install this runtime in the chosen folder. Some installers use their own standard location."
                if S.LANG.IS_WIN else
                "The package manager installs programming languages in its standard location on the system drive.")
        return _summary([{"id": lid, "name": S.LANG.RUNTIMES[lid]["label"], "size_gb": 1.0}],
                        ollama=False, media=False, unknown=True, note=note + " Estimated size: 1 GB.")
    raise DR.DriveError("Unknown install type.")


def known_size(model):
    from . import model_finder as MF, models_catalog as MC
    names = {model, model + ":latest"} if ":" not in model.rsplit("/", 1)[-1] else {model}
    for m in MC.CATALOG:
        if m["name"] in names:
            return m["size_gb"]
    for c in S.SC.COMPONENTS:
        if c.get("ollama_name") in names:
            return c["size_gb"]
    for c in MF.CURATED:
        if c["kind"] == "chat":
            for v in c["variants"]:
                if f'{c["name"]}:{v["tag"]}' in names:
                    return v["size_gb"]
    for m in (S._FINDER_LAST.get("raw") or {}).values():
        if m.get("kind") == "chat":
            for v in m.get("variants") or []:
                try:
                    if MF.pull_name(m, v) in names:
                        return v["size_gb"]
                except Exception:
                    pass
    return None


async def registry_size(model):
    """Read only the public manifest metadata to learn an Ollama model's size."""
    import re, httpx
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,200}", model) or ".." in model:
        return None
    name, tag = model, "latest"
    if ":" in model.rsplit("/", 1)[-1]:
        name, tag = model.rsplit(":", 1)
    parts = name.split("/")
    if parts[0] in ("hf.co", "huggingface.co") and len(parts) == 3:
        url = f"https://huggingface.co/v2/{parts[1]}/{parts[2]}/manifests/{tag}"
    elif len(parts) == 1:
        url = f"https://registry.ollama.ai/v2/library/{parts[0]}/manifests/{tag}"
    elif len(parts) == 2:
        url = f"https://registry.ollama.ai/v2/{parts[0]}/{parts[1]}/manifests/{tag}"
    else:
        return None
    try:
        async with httpx.AsyncClient(timeout=4, follow_redirects=True) as c:
            r = await c.get(url, headers={"Accept": "application/vnd.docker.distribution.manifest.v2+json"})
            if r.status_code != 200:
                return None
            d = r.json()
        total = int((d.get("config") or {}).get("size") or 0) + sum(int(x.get("size") or 0) for x in d.get("layers") or [])
        return round(total / DR.GB, 2) if total > 0 else None
    except Exception:
        return None


def busy_ollama(exclude=None):
    for j in S.OM.JOBS.values():
        if j.get("id") != exclude and j.get("status") == "running" and j.get("kind") in ("pull", "install"):
            return True
    for j in list(S.setup_jobs.jobs.values()):
        if j.get("status") == "running" and j.get("ollama"):
            return True
    for j in list(S.finder_jobs.jobs.values()):
        if j.get("status") == "running" and j.get("ollama"):
            return True
    return False


def set_media(folder):
    prev = S.cfg.get("media_install_dir") or S.SC.default_install_dir()
    dirs = list(S.cfg.get("media_install_dirs") or [])
    for p in (prev,):
        if p and not DR.same(p, folder) and (Path(p) / "ComfyUI").exists() and not any(DR.same(p, x) for x in dirs):
            dirs.append(str(p))
    dirs = [p for p in dirs if not DR.same(p, folder)]
    S.cfg.update({"media_install_dir": folder, "media_install_dirs": dirs[-20:]})


def refuse(e):
    msg = str(e)
    return JSONResponse({"ok": False, "error": msg, "detail": msg, "needs_drive": True}, 403)


def take(d, endpoint):
    """Consume a confirmed drive choice and recheck the drive. Raises DriveError."""
    t = DR.consume((d or {}).get("drive_token"), endpoint, d or {})
    folder = t["folder"]
    if endpoint == FINDER and (d.get("install_dir") or "") and not DR.same(d.get("install_dir"), folder):
        raise DR.DriveError("The install folder differs from the drive choice you confirmed.")
    extra = t.get("move_gb", 0.0)
    DR.validate(t["drive"], folder, t["info"]["disk_gb"], extra_gb=extra)
    # Import-tested checks above; remember only after the final, actual install request.
    if t.get("remember"):
        S.cfg.update({"install_drive_memory": {"drive": t["drive"], "folder": folder}})
    elif t.get("forget"):
        S.cfg.update({"install_drive_memory": {}})
    S.db.audit("user", "install_drive", {"endpoint": endpoint, "drive": t["drive"], "folder": folder,
                                        "move_existing": bool(t.get("move"))}, "approved")
    return t


async def prepare_ollama(t, *, defer_start=False, exclude=None):
    if not t["info"].get("ollama"):
        return None
    return await OL.apply(S.OURL(), t["ollama_dir"], move=bool(t.get("move")),
                          move_confirmed=bool(t.get("move_confirmed")),
                          manual_confirmed=bool(t.get("manual_confirmed")),
                          busy=busy_ollama(exclude), defer_start=defer_start)


def register(server_module):
    global S
    S = server_module
    app = S.app
    OL.bind(S.cfg)

    async def body(req):
        try:
            d = await req.json()
        except Exception:
            raise HTTPException(400, "Invalid JSON.")
        if not isinstance(d, dict):
            raise HTTPException(400, "Invalid JSON.")
        return d

    def bad(e):
        return JSONResponse({"ok": False, "error": str(e), "detail": str(e)}, 400)

    @app.post("/api/drives/options")
    async def drive_options(req: Request):
        d = await body(req)
        try:
            endpoint = DR.clean_endpoint(str(d.get("endpoint") or ""))
            request = d.get("request") or {}
            if not isinstance(request, dict):
                raise DR.DriveError("Invalid install request.")
            request = {k: v for k, v in request.items() if k not in ("drive_token", "approval_token")}
            info, drives = await asyncio.gather(
                describe(endpoint, request),
                asyncio.to_thread(DR.fixed_drives))
            token = DR.create_session(endpoint, request, info)
            ev = DR.evaluate(drives, info["disk_gb"], S.cfg.get("install_drive_memory") or {})
            ol = await OL.status(S.OURL()) if info["ollama"] else None
            if ol:
                a = await asyncio.to_thread(DR.drive_for, ol["current"], drives) if ol.get("current") else None
                ol["current_drive"] = a["path"] if a else ""
            return {"ok": True, "token": token, "endpoint": endpoint, "info": info, "ollama": ol,
                    "previous_media_dir": S.cfg.get("media_install_dir") or "",
                    "sep": os.sep, **ev}
        except DR.DriveError as e:
            return bad(e)

    @app.post("/api/drives/browse")
    async def drive_browse(req: Request):
        d = await body(req)
        try:
            return await asyncio.to_thread(DR.browse, d.get("drive"), d.get("folder"))
        except DR.DriveError as e:
            return bad(e)

    @app.post("/api/drives/inspect")
    async def drive_inspect(req: Request):
        """Show what the chosen folder means for Ollama, without changing anything."""
        d = await body(req)
        try:
            t = DR.get_token(d.get("token"))
            folder = str(d.get("folder") or "")
            if not folder:
                raise DR.DriveError("Choose a folder.")
            ol = await OL.status(S.OURL())
            dest = ol["current"] if d.get("use_current") else OL.target(folder)
            if not d.get("use_current") and ol.get("current") and DR.same(folder, ol["current"]):
                dest = ol["current"]
            ol["dest"] = dest
            ol["changes"] = not (ol.get("current") and DR.same(ol["current"], dest))
            ol["instructions"] = OL.instructions(dest)
            drives = await asyncio.to_thread(DR.fixed_drives)
            a = await asyncio.to_thread(DR.drive_for, ol["current"], drives) if ol.get("current") else None
            ol["current_drive"] = a["path"] if a else ""
            return {"ok": True, "ollama": ol}
        except DR.DriveError as e:
            return bad(e)

    @app.post("/api/drives/select")
    async def drive_select(req: Request):
        d = await body(req)
        try:
            t = DR.get_token(d.get("token"))
            t["state"] = "open"
            drive, folder = d.get("drive"), d.get("folder")
            if not drive or not folder:
                raise DR.DriveError("Choose a drive and an install folder first.")
            p = Path(str(folder)).expanduser()
            if not p.is_absolute():
                raise DR.DriveError("Enter an absolute folder path.")
            folder = str(p)
            old = t["info"]
            if t["endpoint"] == PULL:
                info = dict(old)
            else:
                info = await describe(t["endpoint"], t["request"], folder)
            move = d.get("move") is True
            ol_dest = ""
            use_current = d.get("use_current") is True
            manual = d.get("manual_confirmed") is True
            move_gb = 0.0
            notes = []
            if info["ollama"]:
                ol = await OL.status(S.OURL())
                ol_dest = OL.target(folder)
                if (use_current or (ol.get("current") and DR.same(folder, ol["current"]))) and ol.get("current"):
                    ol_dest = ol["current"]
                    drives = await asyncio.to_thread(DR.fixed_drives)
                    actual = await asyncio.to_thread(DR.drive_for, ol_dest, drives)
                    if not actual or not DR.same(actual["path"], drive):
                        raise DR.DriveError("Ollama's current model folder is not on the chosen drive.")
                    if info["media"] and use_current:
                        raise DR.DriveError("This install also contains image or video components. Choose a JivAI folder, "
                                            "or install the Ollama models separately.")
                installing = t["endpoint"] == OINSTALL or "ollama" in info.get("ids", [])
                # Let the user continue with a user-managed server only after explaining the situation;
                # if they haven't reconfigured Ollama, stop here before anything is downloaded.
                await OL.preflight(S.OURL(), ol_dest, installing=installing, manual_confirmed=manual)
                if ol.get("current") and not DR.same(ol["current"], ol_dest):
                    if move:
                        if t["endpoint"] == OINSTALL:
                            raise DR.DriveError("Move existing models during a model download, not during the Ollama installation.")
                        await asyncio.to_thread(OL.check_move, ol["current"], ol_dest)
                        move_gb = float(ol["existing"].get("gb") or 0)
                    elif ol["existing"].get("files"):
                        notes.append(f"Existing Ollama models stay in {ol['current']}. Ollama will list only the models in {ol_dest} "
                                     "until you move them or switch back.")
                else:
                    move = False
            else:
                move = False

            if t["endpoint"] == LANG and not S.LANG.IS_WIN:
                drives = await asyncio.to_thread(DR.fixed_drives)
                dd = next((x for x in drives if DR.same(x["path"], drive)), None)
                if dd and not dd.get("system"):
                    raise DR.DriveError("The package manager can install programming languages only on the system drive. Choose the system drive.")
            if info["media"]:
                prev = S.cfg.get("media_install_dir") or S.SC.default_install_dir()
                if prev and not DR.same(prev, folder) and (Path(prev) / "ComfyUI").exists():
                    notes.append(f"Existing image and video files stay in {prev}. Jiv reuses an existing ComfyUI and safety check "
                                 "where possible; restart ComfyUI to load models from both folders.")
            selected, folder = await asyncio.to_thread(DR.validate, drive, folder, info["disk_gb"], move_gb)
            t.update(state="selected", drive=selected["path"], folder=folder, info=info, ollama_dir=ol_dest,
                     move=move, move_confirmed=False, move_gb=move_gb, manual_confirmed=manual,
                     remember=d.get("remember") is True,
                     forget=bool(S.cfg.get("install_drive_memory")) and d.get("remember") is False)
            return {"ok": True, "token": d["token"], "drive": selected["path"], "label": selected["label"],
                    "folder": folder, "info": info, "ollama_dir": ol_dest, "move": move,
                    "move_from": (ol["current"] if move else ""), "move_gb": move_gb,
                    "required_gb": DR.required_gb(info["disk_gb"], move_gb),
                    "free_gb": selected["free_gb"], "warning": next(
                        (x["warning"] for x in DR.evaluate([selected], info["disk_gb"])["drives"]), ""),
                    "notes": notes}
        except (DR.DriveError, OSError) as e:
            return bad(e)

    @app.post("/api/drives/confirm")
    async def drive_confirm(req: Request):
        d = await body(req)
        try:
            t = DR.get_token(d.get("token"))
            if t["state"] not in ("selected", "confirmed"):
                raise DR.DriveError("Choose a drive first.")
            if d.get("confirmed") is not True:
                raise DR.DriveError("Confirm the total download size first.")
            if t.get("move") and d.get("move_confirmed") is not True:
                raise DR.DriveError("Confirm moving the existing Ollama models first.")
            t["move_confirmed"] = bool(t.get("move"))
            t["state"] = "confirmed"
            return {"ok": True, "drive_token": d["token"], "install_dir": t["folder"]}
        except DR.DriveError as e:
            return bad(e)

    @app.post("/api/drives/cancel")
    async def drive_cancel(req: Request):
        d = await body(req)
        with DR.LOCK:
            DR.TOKENS.pop(str(d.get("token") or ""), None)
        return {"ok": True}

    @app.get("/api/drives/memory")
    async def drive_memory():
        return {"ok": True, "remembered": S.cfg.get("install_drive_memory") or {},
                "ollama_models_dir": S.cfg.get("ollama_models_dir") or ""}

    @app.post("/api/drives/reset")
    async def drive_reset():
        S.cfg.update({"install_drive_memory": {}})
        return {"ok": True, "remembered": {}}
