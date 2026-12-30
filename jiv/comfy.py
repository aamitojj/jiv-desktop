"""Jiv 1.12.0: ComfyUI local API client, workflow JSON builders, generation queue and local gallery."""
import asyncio, json, os, random, shutil, subprocess, sys, time, uuid
from pathlib import Path
import httpx

from . import devices as DV, media_safety as MS
from .config import data_dir

DEFAULT_URL = "http://127.0.0.1:8188"
IS_WIN = sys.platform == "win32"

PRESETS = [
    {"id": "fast_draft", "label": "Fast draft (512×512, 12 steps)", "mode": "txt2img", "family": "sd15", "width": 512, "height": 512, "steps": 12, "cfg": 7.0},
    {"id": "balanced_sd15", "label": "Balanced SD 1.5 (512×512, 22 steps)", "mode": "txt2img", "family": "sd15", "width": 512, "height": 512, "steps": 22, "cfg": 7.5},
    {"id": "lightning_4step", "label": "SDXL-Lightning (1024×1024, 4 steps)", "mode": "txt2img", "family": "sdxl_lightning", "width": 1024, "height": 1024, "steps": 4, "cfg": 1.8},
    {"id": "portrait_34", "label": "Portrait 3:4 (768×1024, 24 steps)", "mode": "txt2img", "family": "sdxl", "width": 768, "height": 1024, "steps": 24, "cfg": 7.0},
    {"id": "cinematic_169", "label": "Cinematic 16:9 (1024×576, 24 steps)", "mode": "txt2img", "family": "sdxl", "width": 1024, "height": 576, "steps": 24, "cfg": 7.0},
    {"id": "flux_fast", "label": "FLUX.1-schnell (1024×1024, 4 steps)", "mode": "txt2img", "family": "flux", "width": 1024, "height": 1024, "steps": 4, "cfg": 1.0},
    {"id": "short_video_480p", "label": "Short clip (480p, 25 frames, Wan 2.1)", "mode": "txt2vid", "family": "wan21", "width": 640, "height": 480, "steps": 20, "cfg": 6.0, "frames": 25, "fps": 12},
    {"id": "ltx_video_clip", "label": "Short clip (512×320, 33 frames, LTX-Video)", "mode": "txt2vid", "family": "ltxv", "width": 512, "height": 320, "steps": 12, "cfg": 3.0, "frames": 33, "fps": 16},
    {"id": "upscale_4x", "label": "Upscale 4× (RealESRGAN)", "mode": "upscale", "family": "upscale", "width": 0, "height": 0, "steps": 1, "cfg": 1.0},
]


def norm_url(url):
    u = (url or DEFAULT_URL).strip().rstrip("/")
    if not u.startswith(("http://", "https://")):
        u = "http://" + u
    return u


def estimate_eta(mode="txt2img", family="sd15", steps=20, width=512, height=512, frames=25, tier_id="vram_4"):
    """Honest, rough ETA in seconds based on hardware tier, resolution, steps and mode."""
    # Seconds per step for a 512x512 baseline per tier
    base_per_step = {
        "vram_16plus": 0.12,
        "vram_12": 0.22,
        "vram_6_8": 0.35,
        "apple_silicon": 0.45,
        "vram_4": 0.65,
        "cpu_only": 6.5,
    }.get(tier_id or "vram_4", 0.65)
    if mode == "upscale":
        return round({"cpu_only": 25, "vram_4": 4, "vram_6_8": 2.5, "vram_12": 1.8, "vram_16plus": 1.2, "apple_silicon": 3}.get(tier_id, 5), 1)
    px_factor = max(0.5, ((width or 512) * (height or 512)) / (512.0 * 512.0))
    fam_factor = {"sd15": 1.0, "sdxl_lightning": 2.2, "sdxl": 2.4, "flux": 3.2, "wan21": 8.0, "ltxv": 6.0}.get(family or "sd15", 1.5)
    if mode in ("txt2vid", "img2vid"):
        fr_factor = max(1.0, (frames or 25) / 16.0)
        if tier_id == "vram_4":
            fam_factor *= 2.2  # heavy RAM offload on 4 GB
        return round(max(15.0, base_per_step * max(1, steps) * px_factor * fam_factor * fr_factor + 12.0), 0)
    return round(max(2.0, base_per_step * max(1, steps) * px_factor * fam_factor + 2.0), 0)


def _ckpt_node(model_name, offload=None):
    if offload and offload.get("enabled"):
        return {
            "class_type": "CheckpointLoaderAdvancedDisTorch2MultiGPU",
            "inputs": {
                "ckpt_name": model_name,
                "unet_compute_device": offload.get("unet_device", "cuda:0"),
                "unet_virtual_vram_gb": float(offload.get("virtual_vram_gb", 2.0)),
                "unet_donor_device": offload.get("donor_device", "cpu"),
                "clip_compute_device": offload.get("clip_device", "cpu"),
                "clip_virtual_vram_gb": 1.0,
                "clip_donor_device": offload.get("donor_device", "cpu"),
                "vae_device": offload.get("vae_device", "cpu"),
            },
        }
    return {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": model_name}}


def build_workflow(mode, model_name, prompt, negative_prompt="", *, family="sd15", width=512, height=512,
                   steps=20, cfg=7.0, seed=None, denoise=0.65, input_image="", frames=25, fps=12, upscaler="RealESRGAN_x4plus.pth", offload=None):
    """Return a valid ComfyUI API prompt graph (dict of node_id -> {class_type, inputs}) for the requested mode & family."""
    seed = int(seed) if seed is not None and str(seed).strip() != "" and int(seed) >= 0 else random.randint(1, 2**31 - 1)
    sampler = "euler_ancestral" if family == "sdxl_lightning" else ("euler" if family in ("flux", "wan21", "ltxv") else "dpmpp_2m")
    scheduler = "sgm_uniform" if family == "sdxl_lightning" else "normal"

    if mode == "upscale":
        return {
            "1": {"class_type": "LoadImage", "inputs": {"image": input_image}},
            "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": upscaler}},
            "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
            "4": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jiv_upscale", "images": ["3", 0]}},
        }

    if mode in ("txt2vid", "img2vid"):
        wf = {
            "1": _ckpt_node(model_name, offload),
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentVideo" if family == "wan21" else "EmptyLTXVLatentVideo",
                  "inputs": {"width": int(width), "height": int(height), "length": int(frames), "batch_size": 1}},
            "5": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": int(steps), "cfg": float(cfg), "sampler_name": sampler, "scheduler": scheduler,
                "denoise": 1.0, "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
            }},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveAnimatedWEBP", "inputs": {"filename_prefix": "jiv_vid", "fps": float(fps), "lossless": False, "quality": 85, "method": "default", "images": ["6", 0]}},
        }
        if mode == "img2vid" and input_image:
            wf["8"] = {"class_type": "LoadImage", "inputs": {"image": input_image}}
            wf["4"]["inputs"]["image"] = ["8", 0]
        return wf

    if mode == "img2img":
        return {
            "1": _ckpt_node(model_name, offload),
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["1", 1]}},
            "4": {"class_type": "LoadImage", "inputs": {"image": input_image}},
            "5": {"class_type": "VAEEncode", "inputs": {"pixels": ["4", 0], "vae": ["1", 2]}},
            "6": {"class_type": "KSampler", "inputs": {
                "seed": seed, "steps": int(steps), "cfg": float(cfg), "sampler_name": sampler, "scheduler": scheduler,
                "denoise": float(denoise), "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["5", 0],
            }},
            "7": {"class_type": "VAEDecode", "inputs": {"samples": ["6", 0], "vae": ["1", 2]}},
            "8": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jiv_var", "images": ["7", 0]}},
        }

    # Default: txt2img
    return {
        "1": _ckpt_node(model_name, offload),
        "2": {"class_type": "CLIPTextEncode", "inputs": {"text": prompt, "clip": ["1", 1]}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {"text": negative_prompt, "clip": ["1", 1]}},
        "4": {"class_type": "EmptyLatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}},
        "5": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": int(steps), "cfg": float(cfg), "sampler_name": sampler, "scheduler": scheduler,
            "denoise": 1.0, "model": ["1", 0], "positive": ["2", 0], "negative": ["3", 0], "latent_image": ["4", 0],
        }},
        "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
        "7": {"class_type": "SaveImage", "inputs": {"filename_prefix": "jiv_img", "images": ["6", 0]}},
    }


class ComfyClient:
    """Async client for ComfyUI's local HTTP API."""
    def __init__(self, base_url=DEFAULT_URL):
        self.base_url = norm_url(base_url)

    async def ping(self, timeout=2.5):
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.get(self.base_url + "/system_stats")
                if r.status_code == 200:
                    return {"reachable": True, "url": self.base_url, "stats": r.json()}
        except Exception:
            pass
        return {"reachable": False, "url": self.base_url, "stats": None}

    async def list_checkpoints(self, timeout=5.0):
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.get(self.base_url + "/object_info/CheckpointLoaderSimple")
                if r.status_code == 200:
                    info = r.json()
                    req = (info.get("CheckpointLoaderSimple") or {}).get("input", {}).get("required", {})
                    ck = req.get("ckpt_name")
                    if isinstance(ck, list) and ck and isinstance(ck[0], list):
                        return list(ck[0])
        except Exception:
            pass
        return []

    async def upload_image(self, file_path, timeout=30.0):
        p = Path(file_path)
        async with httpx.AsyncClient(timeout=timeout) as c:
            with open(p, "rb") as f:
                r = await c.post(self.base_url + "/upload/image", files={"image": (p.name, f, "application/octet-stream")}, data={"overwrite": "true"})
                r.raise_for_status()
                return r.json()

    async def queue_prompt(self, workflow, client_id=None, timeout=15.0):
        cid = client_id or ("jiv-" + uuid.uuid4().hex[:8])
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(self.base_url + "/prompt", json={"prompt": workflow, "client_id": cid})
            if r.status_code >= 400:
                raise RuntimeError(f"ComfyUI rejected prompt (HTTP {r.status_code}): {r.text[:300]}")
            return r.json()

    async def get_history(self, prompt_id, timeout=10.0):
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(f"{self.base_url}/history/{prompt_id}")
            if r.status_code == 200:
                return r.json().get(prompt_id)
        return None

    async def fetch_output(self, filename, subfolder="", ftype="output", timeout=60.0):
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(self.base_url + "/view", params={"filename": filename, "subfolder": subfolder, "type": ftype})
            r.raise_for_status()
            return r.content


class MediaManager:
    """Manages local image/video generation jobs, safety checks, audit log and gallery storage."""
    def __init__(self, cfg, db):
        self.cfg, self.db = cfg, db
        self.root = data_dir() / "media"
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "gallery.json"
        self.jobs = {}
        self._proc = None
        self._procs = []
        self._inflight = {}
        self._rr = 0

    def _load_gallery(self):
        if self.index_path.exists():
            try: return json.loads(self.index_path.read_text("utf-8"))
            except Exception: pass
        return []

    def _save_gallery(self, items):
        self.index_path.write_text(json.dumps(items[:200], indent=2), "utf-8")

    def gallery(self):
        return self._load_gallery()

    def delete_item(self, item_id):
        items = self._load_gallery()
        keep = []
        removed = False
        for it in items:
            if it.get("id") == item_id:
                removed = True
                p = self.root / it.get("file", "")
                if p.exists() and p.is_file():
                    try: p.unlink()
                    except Exception: pass
            else:
                keep.append(it)
        if removed:
            self._save_gallery(keep)
        return removed

    def gpu_plan(self, gpus=None):
        return DV.plan_comfyui(
            gpus,
            gpu_mode=self.cfg.get("gpu_mode", "auto"),
            media_gpu_mode=self.cfg.get("media_gpu_mode", "auto"),
        )

    def client(self, url=None):
        return ComfyClient(url or self.cfg.get("comfyui_url") or DEFAULT_URL)

    def clients(self, plan=None):
        plan = plan or self.gpu_plan()
        u0 = self.cfg.get("comfyui_url") or DEFAULT_URL
        if plan["effective_mode"] == "parallel" and len(plan["instances"]) >= 2:
            u1 = self.cfg.get("comfyui_secondary_url") or plan["instances"][1]["url"]
            return [ComfyClient(u0), ComfyClient(u1)]
        return [ComfyClient(u0)]

    def _pick_worker(self, plan=None):
        cls = self.clients(plan)
        if len(cls) == 1:
            return cls[0]
        counts = [(self._inflight.get(c.base_url, 0), (i - self._rr) % len(cls), c) for i, c in enumerate(cls)]
        counts.sort(key=lambda x: (x[0], x[1]))
        self._rr = (self._rr + 1) % len(cls)
        return counts[0][2]

    def start_comfyui(self, install_dir, tier_id="vram_4", gpus=None):
        """Start ComfyUI only when installed and explicitly clicked by the user."""
        if self._proc is not None and self._proc.poll() is None:
            return {"ok": True, "already": True, "pid": self._proc.pid}
        root = Path(install_dir) / "ComfyUI"
        main_py = root / "main.py"
        if not main_py.exists():
            alt = root / "ComfyUI" / "main.py"
            if alt.exists(): main_py = alt
            else: return {"ok": False, "error": f"ComfyUI is not installed in {root}. Install it in Setup Center first."}
        py = None
        for cand in (root / "python_embeded" / "python.exe", root / ".venv" / "bin" / "python", root / ".venv" / "Scripts" / "python.exe"):
            if cand.exists(): py = str(cand); break
        py = py or sys.executable
        plan = self.gpu_plan(gpus)
        kw = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}
        started = []
        try:
            for inst in plan["instances"]:
                args = [py, str(main_py), "--listen", "127.0.0.1"] + list(inst["cli_args"])
                if tier_id == "cpu_only" and "--cpu" not in args:
                    args.append("--cpu")
                proc = subprocess.Popen(args, cwd=str(main_py.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, **kw)
                self._procs.append(proc)
                if self._proc is None:
                    self._proc = proc
                started.append({"pid": proc.pid, "port": inst["port"], "url": inst["url"], "device": inst["device_name"], "backend": inst["backend"], "cmd": " ".join(args)})
            return {"ok": True, "pid": started[0]["pid"], "instances": started, "mode": plan["effective_mode"]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def enqueue(self, req: dict, *, adult_mode: bool = False, tier_id: str = "vram_4", agent_name: str = "Jiv"):
        """Validate safety rules, audit-log, and start a queued generation job."""
        mode = str(req.get("mode") or "txt2img").lower()
        prompt = str(req.get("prompt") or "").strip()
        neg = str(req.get("negative_prompt") or "").strip()
        input_img = str(req.get("input_image") or "").strip()
        safety_checker = bool(req.get("safety_checker", True))

        chk = MS.check_request(prompt, neg, mode=mode, has_input_image=bool(input_img), adult_mode=adult_mode, safety_checker=safety_checker)
        if not chk["allowed"]:
            self.db.audit(agent_name, "media_generate", {"mode": mode, "prompt": prompt[:200], "adult_mode": adult_mode, "categories": chk["categories"]}, "blocked", chk["reason"])
            return {"ok": False, "blocked": True, "categories": chk["categories"], "error": chk["reason"]}

        model = str(req.get("model") or "v1-5-pruned-emaonly.safetensors")
        family = str(req.get("family") or "sd15")
        width = int(req.get("width") or 512)
        height = int(req.get("height") or 512)
        steps = int(req.get("steps") or (4 if family in ("sdxl_lightning", "flux") else 20))
        cfg_scale = float(req.get("cfg") or 7.0)
        frames = int(req.get("frames") or 25)
        fps = int(req.get("fps") or 12)
        seed = req.get("seed")
        seed = int(seed) if seed is not None and str(seed).strip() != "" and int(seed) >= 0 else random.randint(1, 2**31 - 1)
        eta = estimate_eta(mode, family, steps, width, height, frames, tier_id)

        jid = uuid.uuid4().hex[:10]
        job = {
            "id": jid, "status": "queued", "progress": 0, "mode": mode, "family": family, "model": model,
            "prompt": prompt, "negative_prompt": chk["negative_prompt"], "seed": seed, "width": width, "height": height,
            "steps": steps, "frames": frames if mode in ("txt2vid", "img2vid") else 1, "adult_mode": bool(adult_mode),
            "safety_checker": chk["safety_checker"], "eta_s": eta, "started": time.time(), "error": "", "item": None,
        }
        self.jobs[jid] = job
        self.db.audit(agent_name, "media_generate", {"id": jid, "mode": mode, "model": model, "seed": seed, "adult_mode": adult_mode, "prompt": prompt[:200]}, "queued")

        plan = self.gpu_plan()
        offload_cfg = plan["offload"] if plan["effective_mode"] == "offload" else None
        cl = self._pick_worker(plan)
        job["worker_url"] = cl.base_url
        job["gpu_mode"] = plan["effective_mode"]
        self._inflight[cl.base_url] = self._inflight.get(cl.base_url, 0) + 1

        async def run():
            job["status"] = "running"; job["progress"] = 10
            try:
                up_name = ""
                if input_img and Path(input_img).exists():
                    up = await cl.upload_image(input_img)
                    up_name = up.get("name") or Path(input_img).name
                wf = build_workflow(mode, model, prompt, chk["negative_prompt"], family=family, width=width, height=height,
                                    steps=steps, cfg=cfg_scale, seed=seed, input_image=up_name, frames=frames, fps=fps, offload=offload_cfg)
                qres = await cl.queue_prompt(wf)
                pid = qres.get("prompt_id")
                if not pid:
                    raise RuntimeError("ComfyUI did not return a prompt_id.")
                job["progress"] = 25
                hist = None
                for i in range(600):
                    await asyncio.sleep(0.5)
                    hist = await cl.get_history(pid)
                    if hist and hist.get("outputs"):
                        break
                    job["progress"] = min(90, 25 + int(i * 0.5))
                if not hist or not hist.get("outputs"):
                    raise RuntimeError("ComfyUI timed out waiting for output.")
                # Extract first image or video output
                out_info = None
                for node_out in hist["outputs"].values():
                    for key in ("images", "gifs", "videos"):
                        if node_out.get(key):
                            out_info = node_out[key][0]; break
                    if out_info: break
                if not out_info:
                    raise RuntimeError("ComfyUI finished but returned no output file.")
                raw = await cl.fetch_output(out_info["filename"], out_info.get("subfolder", ""), out_info.get("type", "output"))
                ext = Path(out_info["filename"]).suffix or (".webp" if mode in ("txt2vid", "img2vid") else ".png")
                fname = f"{jid}{ext}"
                fpath = self.root / fname
                fpath.write_bytes(raw)

                # Local output check (age/NSFW classifier where available)
                if ext.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                    ochk = await asyncio.to_thread(MS.check_output_image, fpath, adult_mode, chk["safety_checker"])
                    if ochk["discarded"]:
                        job["status"] = "discarded"; job["error"] = ochk["reason"]
                        self.db.audit(agent_name, "media_output_check", {"id": jid, "classifier": ochk["classifier"]}, "discarded", ochk["reason"])
                        return

                item = {
                    "id": jid, "file": fname, "url": f"/api/media/file/{fname}", "kind": "video" if mode in ("txt2vid", "img2vid") else "image",
                    "mode": mode, "model": model, "family": family, "prompt": prompt, "seed": seed, "width": width, "height": height,
                    "adult_mode": bool(adult_mode), "created": time.time(),
                }
                gal = self._load_gallery(); gal.insert(0, item); self._save_gallery(gal)
                job["item"] = item; job["progress"] = 100; job["status"] = "done"
                self.db.audit(agent_name, "media_generate", {"id": jid, "file": fname, "mode": mode, "model": model, "seed": seed}, "ok")
            except Exception as e:
                job["status"] = "error"; job["error"] = str(e)
                self.db.audit(agent_name, "media_generate", {"id": jid, "mode": mode, "model": model}, "error", str(e)[:300])
            finally:
                self._inflight[cl.base_url] = max(0, self._inflight.get(cl.base_url, 1) - 1)

        asyncio.create_task(run())
        return {"ok": True, "job": job}


    async def _run_one_bench(self, client, wf, timeout_s=120.0):
        t0 = time.perf_counter()
        qres = await client.queue_prompt(wf)
        pid = qres.get("prompt_id")
        if not pid:
            raise RuntimeError("No prompt_id returned")
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            h = await client.get_history(pid)
            if h:
                return round(time.perf_counter() - t0, 3)
            await asyncio.sleep(0.1)
        raise TimeoutError("Benchmark timed out")

    async def run_benchmark(self, *, model="v1-5-pruned-emaonly.safetensors", family="sd15", width=512, height=512, steps=12, gpus=None):
        """Compare Single GPU vs Offload (CLIP/VAE offloaded) vs Parallel (2 ComfyUI instances)."""
        plan_single = DV.plan_comfyui(gpus, gpu_mode="single", media_gpu_mode="single")
        plan_off = DV.plan_comfyui(gpus, gpu_mode="split", media_gpu_mode="offload")
        plan_par = DV.plan_comfyui(gpus, gpu_mode="split", media_gpu_mode="parallel")
        prompt = "scenic mountain lake at sunrise, painterly landscape"
        c0 = self.client()
        p0 = await c0.ping()
        if not p0["reachable"]:
            return {"ok": False, "error": f"Primary ComfyUI ({c0.base_url}) is not reachable. Start ComfyUI first."}

        results = {}
        wf_single = build_workflow("txt2img", model, prompt, "", family=family, width=width, height=height, steps=steps, seed=101)
        s_sec = await self._run_one_bench(c0, wf_single)
        s_ipm = round(60.0 / max(s_sec, 0.001), 2)
        results["single"] = {"status": "ok", "images": 1, "seconds": s_sec, "images_per_min": s_ipm, "speedup": 1.0,
                             "device": plan_single["primary_gpu"] or "Primary GPU"}

        if plan_off["offload"]["enabled"]:
            try:
                wf_off = build_workflow("txt2img", model, prompt, "", family=family, width=width, height=height, steps=steps, seed=102, offload=plan_off["offload"])
                o_sec = await self._run_one_bench(c0, wf_off)
                o_ipm = round(60.0 / max(o_sec, 0.001), 2)
                results["offload"] = {"status": "ok", "images": 1, "seconds": o_sec, "images_per_min": o_ipm,
                                      "speedup": round(o_ipm / max(s_ipm, 0.001), 2),
                                      "note": plan_off["explanation"]}
            except Exception as e:
                results["offload"] = {"status": "skipped", "reason": f"ComfyUI-MultiGPU not active or failed: {e}"}
        else:
            results["offload"] = {"status": "skipped", "reason": "Offload mode is not applicable on this hardware."}

        u1 = self.cfg.get("comfyui_secondary_url") or (plan_par["instances"][1]["url"] if len(plan_par["instances"]) >= 2 else "")
        if u1:
            c1 = ComfyClient(u1)
            p1 = await c1.ping()
            if p1["reachable"]:
                t0 = time.perf_counter()
                wf_a = build_workflow("txt2img", model, prompt, "", family=family, width=width, height=height, steps=steps, seed=103)
                wf_b = build_workflow("txt2img", model, prompt, "", family=family, width=width, height=height, steps=steps, seed=104)
                await asyncio.gather(self._run_one_bench(c0, wf_a), self._run_one_bench(c1, wf_b))
                p_sec = round(time.perf_counter() - t0, 3)
                p_ipm = round(120.0 / max(p_sec, 0.001), 2)
                results["parallel"] = {"status": "ok", "images": 2, "seconds": p_sec, "images_per_min": p_ipm,
                                       "speedup": round(p_ipm / max(s_ipm, 0.001), 2),
                                       "note": plan_par["explanation"]}
            else:
                results["parallel"] = {"status": "skipped", "reason": f"Secondary ComfyUI ({u1}) is not running."}
        else:
            results["parallel"] = {"status": "skipped", "reason": "Only one GPU detected."}

        return {"ok": True, "params": {"model": model, "width": width, "height": height, "steps": steps}, "results": results}
