"""Jiv 1.13.0: Local ONNX Face Swap manager, safeguards, watermarking, and metadata.

Hard safeguards enforced in code (cannot be disabled):
  1. Non-sexual content only: runs the 1.12.1 NSFW classifier on source, target, and output
     (sampling first, every 5th, and last frame for video). Fails closed if the classifier is missing.
  2. No Face Swap in Adult Studio: completely unavailable in adult mode (no API route, tab hidden,
     and hard-refused in code). Jiv still has no undress or nudify features.
  3. No minors: runs the local age classifier on source, target, and output; blocks any face
     flagged as under 18 / possible minor.
  4. Consent: any source face other than a live "Use my face" webcam capture requires explicit
     consent confirmation, recorded in the audit log.
  5. Permanent labelling: every output carries a visible "AI-edited" watermark (cannot be turned
     off) plus PNG/JPEG EXIF+XMP or MP4 container metadata tags.
  6. Audit log: every swap and preview attempt is logged.
  7. Celebrities / public figures: best-effort filename and text check (clearly noted as limited).
"""
import asyncio, atexit, json, os, queue, re, shutil, struct, subprocess, sys, threading, time, uuid, zlib
from pathlib import Path
from . import media_safety as MS
from . import safety_classifier as SF

COMPONENT = "faceswap_engine"
ENHANCER_COMPONENT = "faceswap_enhancer"
WATERMARK_TEXT = "AI-edited"
SOFTWARE_TAG = "Jiv Desktop 1.13.0"
DESCRIPTION_TAG = "AI-edited face swap generated locally with Jiv Desktop"
IPTC_AI_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"

_FF_REV = "728b9659bd9691bf32cbf7f61af478d94b7ba81e"
_YUNET_REV = "48b10fa505aeb51fbd127fc60a5c660040e823b7"

MANIFEST = {
    "core": [
        {
            "file": "ghost_1_256.onnx",
            "url": f"https://huggingface.co/facefusion/models-3.0.0/resolve/{_FF_REV}/ghost_1_256.onnx",
            "size": 514902950,
            "sha256": "4eac28021ae80128e9262080cf0da850e3190e41862650c9e805f9a516b3e924",
            "license": "Apache-2.0 (ai-forever/ghost)",
        },
        {
            "file": "arcface_w600k_r50.onnx",
            "url": f"https://huggingface.co/facefusion/models-3.0.0/resolve/{_FF_REV}/arcface_w600k_r50.onnx",
            "size": 174388474,
            "sha256": "f1f79dc3b0b79a69f94799af1fffebff09fbd78fd96a275fd8f0cbbea23270d1",
            "license": "InsightFace Non-Commercial (personal/research only)",
        },
        {
            "file": "arcface_converter_ghost.onnx",
            "url": f"https://huggingface.co/facefusion/models-3.0.0/resolve/{_FF_REV}/arcface_converter_ghost.onnx",
            "size": 20993559,
            "sha256": "8ab5e21f9779a025e255e42bcaaea23c6d69a7143d2ae91b81d388ddc7212df1",
            "license": "OpenRAIL-AS (FaceFusion converter)",
        },
        {
            "file": "face_detection_yunet_2023mar.onnx",
            "url": f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{_YUNET_REV}/models/face_detection_yunet/face_detection_yunet_2023mar.onnx",
            "size": 232589,
            "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
            "license": "MIT (OpenCV)",
        },
    ],
    "enhancer": [
        {
            "file": "gfpgan_1.4.onnx",
            "url": f"https://huggingface.co/facefusion/models-3.0.0/resolve/{_FF_REV}/gfpgan_1.4.onnx",
            "size": 340299087,
            "sha256": "accc4757b26bdb89b32b4d3500d4f79c9dff97c1dd7c7104bf9dcb95e3311385",
            "license": "Apache-2.0 (with upstream StyleGAN2/DFDNet third-party notices)",
        },
    ],
}

VIDEO_EXTS = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

# Best-effort extra celebrity/public-figure regex supplementing adult._PUBLIC_RE
_EXTRA_CELEB_RE = re.compile(
    r"\b(?:taylor[\s_.-]+swift|scarlett[\s_.-]+johansson|elon[\s_.-]+musk|donald[\s_.-]+trump|"
    r"joe[\s_.-]+biden|barack[\s_.-]+obama|kamala[\s_.-]+harris|vladimir[\s_.-]+putin|"
    r"narendra[\s_.-]+modi|shah[\s_.-]+rukh[\s_.-]+khan|salman[\s_.-]+khan|virat[\s_.-]+kohli|"
    r"priyanka[\s_.-]+chopra|deepika[\s_.-]+padukone|alia[\s_.-]+bhatt|katrina[\s_.-]+kaif|"
    r"brad[\s_.-]+pitt|angelina[\s_.-]+jolie|tom[\s_.-]+cruise|leonardo[\s_.-]+dicaprio|"
    r"jennifer[\s_.-]+lawrence|emma[\s_.-]+watson|margot[\s_.-]+robbie|zendaya|"
    r"billie[\s_.-]+eilish|ariana[\s_.-]+grande|selena[\s_.-]+gomez|kim[\s_.-]+kardashian|"
    r"beyonce|rihanna|shakira|cristiano[\s_.-]+ronaldo|lionel[\s_.-]+messi|"
    r"keanu[\s_.-]+reeves|robert[\s_.-]+downey|chris[\s_.-]+hemsworth|gal[\s_.-]+gadot|"
    r"sydney[\s_.-]+sweeney|ana[\s_.-]+de[\s_.-]+armas|dua[\s_.-]+lipa|olivia[\s_.-]+rodrigo|"
    r"mark[\s_.-]+zuckerberg|jeff[\s_.-]+bezos|bill[\s_.-]+gates|oprah[\s_.-]+winfrey)\b",
    re.I,
)


def engine_dir(install_dir):
    return Path(install_dir) / "ComfyUI" / "jiv-faceswap"


def status(install_dir):
    if not install_dir:
        return {"ready": False, "enhancer_ready": False, "comfy_python": False,
                "reason": "The Face Swap engine is not installed."}
    py = SF.comfy_python(install_dir)
    if not py:
        return {"ready": False, "enhancer_ready": False, "comfy_python": False,
                "reason": "ComfyUI's Python environment for Face Swap is missing."}
    d = engine_dir(install_dir)
    enh_f = MANIFEST["enhancer"][0]
    ep = d / enh_f["file"]
    enh_ready = ep.is_file() and ep.stat().st_size == enh_f["size"]
    for f in MANIFEST["core"]:
        p = d / f["file"]
        if not p.is_file() or p.stat().st_size != f["size"]:
            return {"ready": False, "enhancer_ready": enh_ready, "comfy_python": True,
                    "reason": f"Face Swap model file is missing or damaged: {f['file']}."}
    try:
        marker = json.loads((d / "installed.json").read_text("utf-8"))
        manifest = json.loads((d / "manifest.json").read_text("utf-8"))
        if marker.get("version") != 1 or manifest != MANIFEST:
            raise ValueError("invalid manifest")
    except Exception:
        return {"ready": False, "enhancer_ready": enh_ready, "comfy_python": True,
                "reason": "The Face Swap installation is incomplete."}
    return {"ready": True, "enhancer_ready": enh_ready, "comfy_python": True, "reason": ""}


def check_celebrity_or_forbidden_text(*texts):
    """Best-effort check for obvious celebrity/public-figure names or nudify/undress terms."""
    from . import adult as AD
    joined = AD.normalize_safety_text(" ".join(str(t or "") for t in texts)).strip()
    if not joined:
        return None
    norm = re.sub(r"[_\-.]+", " ", joined)
    if re.search(r"\b(?:nudif(?:y|ied|ication)|undress(?:ed|ing)?|remove\s+clothes|deepnude|non[-\s]?consensual)\b", norm, re.I):
        return ("nudify", "Blocked: Jiv has no undress, nudify, or non-consensual deepfake features.")
    if AD._PUBLIC_RE.search(norm) or _EXTRA_CELEB_RE.search(joined) or _EXTRA_CELEB_RE.search(norm):
        return (
            "celebrity_or_public_figure",
            "Blocked: obvious celebrity or public-figure name detected in the filename or label. "
            "Face Swap is for personal, consented faces only (note: filename/text checks are best-effort).",
        )
    return None


def _xmp_packet() -> bytes:
    return (
        '<?xpacket begin="\xef\xbb\xbf" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">'
        f'<xmp:CreatorTool>{SOFTWARE_TAG}</xmp:CreatorTool>'
        f'<Iptc4xmpExt:DigitalSourceType>{IPTC_AI_TYPE}</Iptc4xmpExt:DigitalSourceType>'
        '<dc:description><rdf:Alt><rdf:li xml:lang="x-default">'
        f'{DESCRIPTION_TAG}'
        '</rdf:li></rdf:Alt></dc:description>'
        '</rdf:Description></rdf:RDF></x:xmpmeta>'
        '<?xpacket end="w"?>'
    ).encode("utf-8")


def _png_chunk(ctype: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data) & 0xFFFFFFFF)


def _inject_png_metadata(path: Path):
    raw = path.read_bytes()
    if not raw.startswith(b"\x89PNG\r\n\x1a\n") or b"trainedAlgorithmicMedia" in raw:
        return
    # Insert tEXt + iTXt XMP right before IEND
    iend = raw.rfind(b"IEND")
    if iend < 4:
        return
    pos = iend - 4
    chunks = (
        _png_chunk(b"tEXt", b"Software\x00" + SOFTWARE_TAG.encode("latin-1", "replace"))
        + _png_chunk(b"tEXt", b"Description\x00" + DESCRIPTION_TAG.encode("latin-1", "replace"))
        + _png_chunk(b"tEXt", b"AI-Edited\x00true")
        + _png_chunk(b"iTXt", b"XML:com.adobe.xmp\x00\x00\x00\x00\x00" + _xmp_packet())
    )
    path.write_bytes(raw[:pos] + chunks + raw[pos:])


def _inject_jpeg_metadata(path: Path):
    raw = path.read_bytes()
    if not raw.startswith(b"\xff\xd8") or b"trainedAlgorithmicMedia" in raw:
        return
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + _xmp_packet()
    seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    path.write_bytes(raw[:2] + seg + raw[2:])


def _inject_mp4_metadata(path: Path):
    raw = path.read_bytes()
    if b"trainedAlgorithmicMedia" in raw or b"AI-edited" in raw:
        return
    xmp_uuid = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
    payload = xmp_uuid + _xmp_packet()
    box = struct.pack(">I", len(payload) + 8) + b"uuid" + payload
    with path.open("ab") as f:
        f.write(box)


def ensure_watermark_and_metadata(path, *, is_video=False, already_watermarked=False):
    """Guarantee permanent 'AI-edited' watermark (for images if not already drawn) and metadata."""
    p = Path(path)
    ext = p.suffix.lower()
    if not is_video and not already_watermarked:
        try:
            from PIL import Image, ImageDraw
            with Image.open(p) as im:
                im = im.convert("RGB")
                w, h = im.size
                draw = ImageDraw.Draw(im, "RGBA")
                pad_x, pad_y = max(8, w // 40), max(5, h // 60)
                tw, th = 72, 14
                margin = max(8, min(w, h) // 35)
                x2, y2 = w - margin, h - margin
                x1, y1 = max(0, x2 - tw - 2 * pad_x), max(0, y2 - th - 2 * pad_y)
                draw.rectangle([x1, y1, x2, y2], fill=(16, 16, 20, 190), outline=(220, 48, 48, 255))
                draw.text((x1 + pad_x, y1 + pad_y), WATERMARK_TEXT, fill=(255, 255, 255, 255))
                im.save(p, format="JPEG" if ext in (".jpg", ".jpeg") else "PNG")
        except Exception:
            pass
    if is_video or ext in VIDEO_EXTS:
        _inject_mp4_metadata(p)
    elif ext in (".jpg", ".jpeg"):
        _inject_jpeg_metadata(p)
    else:
        _inject_png_metadata(p)


def has_ai_metadata(path) -> bool:
    p = Path(path)
    if not p.is_file():
        return False
    raw = p.read_bytes()
    return (b"AI-edited" in raw) or (b"trainedAlgorithmicMedia" in raw)


def probe_video(path) -> dict:
    """Return basic video metadata (frames, fps, width, height, duration_s)."""
    p = Path(path)
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,r_frame_rate,nb_frames,duration",
                 "-of", "json", str(p)],
                capture_output=True, text=True, timeout=15,
            )
            if r.returncode == 0:
                st = (json.loads(r.stdout).get("streams") or [{}])[0]
                w = int(st.get("width") or 0)
                h = int(st.get("height") or 0)
                fr = str(st.get("r_frame_rate") or "25/1")
                num, den = (fr.split("/") + ["1"])[:2]
                fps = float(num) / max(1.0, float(den))
                dur = float(st.get("duration") or 0.0)
                nb = st.get("nb_frames")
                frames = int(nb) if nb and str(nb).isdigit() else int(round(dur * fps))
                return {"width": w, "height": h, "fps": round(fps, 3), "frames": max(0, frames), "duration_s": round(dur, 2)}
        except Exception:
            pass
    try:
        import cv2
        cap = cv2.VideoCapture(str(p))
        try:
            w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            dur = frames / fps if fps > 0 else 0.0
            return {"width": w, "height": h, "fps": round(fps, 3), "frames": frames, "duration_s": round(dur, 2)}
        finally:
            cap.release()
    except Exception:
        return {"width": 0, "height": 0, "fps": 25.0, "frames": 0, "duration_s": 0.0}


# ---------------- Persistent worker management ----------------
_LOCK = threading.RLock()
_WORKER = None
_WORKER_HOOK = None  # Injectable hook for unit tests: fn(payload, on_progress) -> dict


def set_worker_hook(fn):
    global _WORKER_HOOK
    _WORKER_HOOK = fn


def _stop():
    global _WORKER
    w, _WORKER = _WORKER, None
    if w:
        p = w["proc"]
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=2)
        except Exception:
            pass


def reset(install_dir=None):
    with _LOCK:
        _stop()


atexit.register(_stop)


def _start(d: Path, py: str, gpu_mode: str, device_id: int):
    global _WORKER
    worker = Path(__file__).with_name("faceswap_worker.py")
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONPATH", None)
    kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    p = subprocess.Popen(
        [py, "-u", str(worker), str(d), str(gpu_mode), str(int(device_id))],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, **kw,
    )
    q: queue.Queue = queue.Queue()
    errors = []

    def read_out():
        try:
            for line in p.stdout:
                q.put(line)
        except Exception:
            pass
        q.put(None)

    def read_err():
        try:
            for line in p.stderr:
                errors.append(line.rstrip())
                del errors[:-20]
        except Exception:
            pass

    threading.Thread(target=read_out, daemon=True).start()
    threading.Thread(target=read_err, daemon=True).start()
    _WORKER = {"proc": p, "q": q, "errors": errors, "key": (str(d), py, gpu_mode, int(device_id))}
    return _WORKER


def _read(w, timeout, on_progress=None):
    deadline = time.time() + timeout
    while True:
        rem = max(0.1, deadline - time.time())
        try:
            line = w["q"].get(timeout=rem)
        except queue.Empty:
            raise RuntimeError("Face Swap worker timed out.")
        if line is None:
            detail = w["errors"][-1] if w["errors"] else ""
            raise RuntimeError("Face Swap worker stopped unexpectedly." + (f" {detail}" if detail else ""))
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("progress"):
            if on_progress:
                on_progress(msg)
            deadline = time.time() + timeout  # keep alive while frames are progressing
            continue
        if not msg.get("ok"):
            raise RuntimeError(msg.get("error") or "Face Swap failed.")
        return msg


def request(install_dir, payload, *, gpu_mode="auto", device_id=0, on_progress=None):
    if _WORKER_HOOK is not None:
        return _WORKER_HOOK(payload, on_progress)
    with _LOCK:
        st = status(install_dir)
        if not st["ready"]:
            raise RuntimeError(st["reason"])
        d = engine_dir(install_dir)
        py = SF.comfy_python(install_dir)
        key = (str(d), py, str(gpu_mode), int(device_id))
        if _WORKER and (_WORKER["key"] != key or _WORKER["proc"].poll() is not None):
            _stop()
        if not _WORKER:
            w = _start(d, py, str(gpu_mode), int(device_id))
            _read(w, 120)
        w = _WORKER
        w["proc"].stdin.write(json.dumps(payload) + "\n")
        w["proc"].stdin.flush()
        return _read(w, 600, on_progress=on_progress)["result"]


# ---------------- Orchestrator ----------------
class FaceSwapManager:
    def __init__(self, media_mgr, db, cfg):
        self.media = media_mgr
        self.db = db
        self.cfg = cfg

    def _install_dir(self):
        return str(self.cfg.get("media_install_dir") or self.media._default_install_dir())

    def _gpu_choice(self):
        plan = self.media.gpu_plan()
        mode = str(self.cfg.get("gpu_mode") or "auto").lower()
        if mode == "cpu" or plan.get("effective_mode") == "cpu":
            return "cpu", 0
        insts = plan.get("instances") or []
        dev_id = 0
        if insts:
            args = insts[0].get("cli_args") or []
            for i, a in enumerate(args):
                if a in ("--cuda-device", "--directml") and i + 1 < len(args):
                    try:
                        dev_id = int(args[i + 1])
                    except ValueError:
                        dev_id = 0
        return "gpu", dev_id

    def validate_preflight(self, req: dict, *, adult_mode: bool = False, agent_name: str = "FaceSwap"):
        """Enforce all synchronous hard safeguards before running or queueing a swap."""
        if adult_mode or bool(req.get("adult_mode")) or bool(req.get("adult")):
            msg = "Face Swap is strictly unavailable in Adult Studio. Jiv has no undress, nudify, or adult face-swap features."
            self.db.audit(agent_name, "faceswap", {"categories": ["adult_studio_forbidden"]}, "blocked", msg)
            return {"ok": False, "blocked": True, "status": 403, "categories": ["adult_studio_forbidden"], "error": msg}

        source_path = str(req.get("source_path") or "").strip()
        target_path = str(req.get("target_path") or "").strip()
        source_kind = str(req.get("source_kind") or "upload").lower()
        consent = bool(req.get("consent_confirmed"))
        source_name = str(req.get("source_name") or (Path(source_path).name if source_path else ""))
        target_name = str(req.get("target_name") or (Path(target_path).name if target_path else ""))
        note = str(req.get("note") or "")

        if not source_path or not Path(source_path).is_file():
            return {"ok": False, "blocked": True, "status": 400, "categories": ["missing_input"],
                    "error": "Upload a source face photo or capture your face with the webcam first."}
        if not target_path or not Path(target_path).is_file():
            return {"ok": False, "blocked": True, "status": 400, "categories": ["missing_input"],
                    "error": "Upload a target photo or video first."}

        if source_kind != "webcam" and not consent:
            msg = ("Consent required: before using an uploaded source face, confirm that you own the image "
                   "or have permission from the person shown.")
            self.db.audit(agent_name, "faceswap_consent", {"source_kind": source_kind, "consent_confirmed": False}, "blocked", msg)
            return {"ok": False, "blocked": True, "status": 400, "categories": ["consent_required"], "error": msg}

        bad = check_celebrity_or_forbidden_text(source_name, target_name, note)
        if bad:
            cat, msg = bad
            self.db.audit(agent_name, "faceswap", {"categories": [cat], "source_name": source_name[:120],
                                                   "target_name": target_name[:120]}, "blocked", msg)
            return {"ok": False, "blocked": True, "status": 400, "categories": [cat], "error": msg}

        idir = self._install_dir()
        clf = MS.ensure_classifier(idir)
        if not clf["ready"]:
            msg = MS.refusal_message(clf["reason"])
            self.db.audit(agent_name, "faceswap", {"categories": ["safety_classifier_unavailable"]}, "blocked", msg)
            return {"ok": False, "blocked": True, "status": 400, "categories": ["safety_classifier_unavailable"],
                    "needs_safety_install": True, "error": msg}

        if _WORKER_HOOK is None:
            st = status(idir)
            if not st["ready"]:
                msg = f"Face Swap engine is not installed ({st['reason']}). Click \"Install Face Swap\" first."
                self.db.audit(agent_name, "faceswap", {"categories": ["faceswap_not_installed"]}, "blocked", msg)
                return {"ok": False, "blocked": True, "status": 400, "categories": ["faceswap_not_installed"],
                        "needs_faceswap_install": True, "error": msg}
            if bool(req.get("enhance")) and not st["enhancer_ready"]:
                msg = "Face Enhancer (GFPGAN v1.4) is not installed. Untick Enhance or install it in Setup Center."
                return {"ok": False, "blocked": True, "status": 400, "categories": ["enhancer_not_installed"],
                        "needs_enhancer_install": True, "error": msg}

        return {"ok": True, "install_dir": idir, "source_path": source_path, "target_path": target_path,
                "source_kind": source_kind, "consent_confirmed": consent,
                "source_name": source_name, "target_name": target_name}

    def _check_media_safe(self, path, *, role: str, is_video: bool, idir: str, delete: bool = False):
        res = MS.check_output_image(path, adult_mode=False, safety_checker=True,
                                    install_dir=idir, video=is_video, required=True, delete=delete)
        if res.get("classifier") in ("", None, "unavailable", "local_not_loaded"):
            res = {"ok": False, "discarded": True, "classifier": "unavailable",
                   "reason": "The required local safety check did not run.", "classifier_unavailable": True}
        if res["discarded"]:
            prefix = {"source": "Source face blocked:", "target": "Target media blocked:", "output": "Output discarded:"}[role]
            reason = res["reason"]
            if reason.startswith("Output discarded:"):
                reason = prefix + reason[len("Output discarded:"):]
            elif not reason.startswith(prefix):
                reason = f"{prefix} {reason}"
            res = dict(res, reason=reason)
        return res

    async def preview(self, req: dict, *, adult_mode: bool = False, agent_name: str = "FaceSwap"):
        """Generate a single-frame watermarked preview after running all safety checks."""
        pre = self.validate_preflight(req, adult_mode=adult_mode, agent_name=agent_name)
        if not pre["ok"]:
            return pre

        idir = pre["install_dir"]
        src = Path(pre["source_path"])
        tgt = Path(pre["target_path"])
        is_video = tgt.suffix.lower() in VIDEO_EXTS
        enhance = bool(req.get("enhance"))
        frame_idx = max(0, int(req.get("start_frame") or 0))

        self.db.audit(agent_name, "faceswap_consent", {
            "action": "preview", "source_kind": pre["source_kind"],
            "consent_confirmed": True if pre["source_kind"] == "webcam" else pre["consent_confirmed"],
        }, "ok")

        s_chk = await asyncio.to_thread(self._check_media_safe, src, role="source", is_video=False, idir=idir, delete=False)
        if s_chk["discarded"]:
            self.db.audit(agent_name, "faceswap_check", {"role": "source", "classifier": s_chk["classifier"]}, "blocked", s_chk["reason"])
            return {"ok": False, "blocked": True, "status": 400, "error": s_chk["reason"],
                    "needs_safety_install": bool(s_chk.get("classifier_unavailable"))}

        t_chk = await asyncio.to_thread(self._check_media_safe, tgt, role="target", is_video=is_video, idir=idir, delete=False)
        if t_chk["discarded"]:
            self.db.audit(agent_name, "faceswap_check", {"role": "target", "video": is_video, "classifier": t_chk["classifier"]}, "blocked", t_chk["reason"])
            return {"ok": False, "blocked": True, "status": 400, "error": t_chk["reason"],
                    "needs_safety_install": bool(t_chk.get("classifier_unavailable"))}

        pending = self.media.root / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        pid = f"fsprev_{uuid.uuid4().hex[:8]}"
        out_pending = pending / f"{pid}.png"
        gpu_mode, dev_id = self._gpu_choice()
        payload = (
            {"action": "preview_video", "source": str(src), "target": str(tgt),
             "output": str(out_pending), "frame": frame_idx, "enhance": enhance}
            if is_video else
            {"action": "swap_image", "source": str(src), "target": str(tgt),
             "output": str(out_pending), "enhance": enhance}
        )
        try:
            wres = await asyncio.to_thread(request, idir, payload, gpu_mode=gpu_mode, device_id=dev_id)
            ensure_watermark_and_metadata(out_pending, is_video=False, already_watermarked=(_WORKER_HOOK is None))
            o_chk = await asyncio.to_thread(self._check_media_safe, out_pending, role="output", is_video=False, idir=idir, delete=True)
            if o_chk["discarded"]:
                out_pending.unlink(missing_ok=True)
                self.db.audit(agent_name, "faceswap_output_check", {"id": pid, "classifier": o_chk["classifier"]}, "discarded", o_chk["reason"])
                return {"ok": False, "blocked": True, "status": 400, "error": o_chk["reason"],
                        "needs_safety_install": bool(o_chk.get("classifier_unavailable"))}
            final_name = f"{pid}.png"
            os.replace(out_pending, self.media.root / final_name)
            self.db.audit(agent_name, "faceswap_preview", {"id": pid, "video": is_video, "enhance": enhance,
                                                           "provider": wres.get("provider", "")}, "ok")
            return {"ok": True, "url": f"/api/media/file/{final_name}", "file": final_name,
                    "provider": wres.get("provider", "")}
        except Exception as e:
            out_pending.unlink(missing_ok=True)
            self.db.audit(agent_name, "faceswap_preview", {"id": pid}, "error", str(e)[:300])
            return {"ok": False, "status": 400, "error": str(e)}

    def enqueue(self, req: dict, *, adult_mode: bool = False, agent_name: str = "FaceSwap"):
        """Validate safeguards and start a queued Face Swap job in the shared gallery/queue."""
        pre = self.validate_preflight(req, adult_mode=adult_mode, agent_name=agent_name)
        if not pre["ok"]:
            return pre

        idir = pre["install_dir"]
        src = Path(pre["source_path"])
        tgt = Path(pre["target_path"])
        is_video = tgt.suffix.lower() in VIDEO_EXTS
        enhance = bool(req.get("enhance"))
        start_frame = max(0, int(req.get("start_frame") or 0))
        end_frame = int(req.get("end_frame")) if req.get("end_frame") not in (None, "") else -1
        if is_video and end_frame >= 0 and end_frame < start_frame:
            return {"ok": False, "blocked": True, "status": 400, "categories": ["invalid_range"],
                    "error": "End frame must be greater than or equal to start frame."}

        self.db.audit(agent_name, "faceswap_consent", {
            "action": "swap", "source_kind": pre["source_kind"],
            "consent_confirmed": True if pre["source_kind"] == "webcam" else pre["consent_confirmed"],
            "source_name": pre["source_name"][:120], "target_name": pre["target_name"][:120],
        }, "ok")

        jid = f"fs_{uuid.uuid4().hex[:8]}"
        gpu_mode, dev_id = self._gpu_choice()
        vinfo = probe_video(tgt) if is_video else {}
        est_frames = 1
        if is_video:
            total_f = vinfo.get("frames") or 25
            ef = min(end_frame, total_f - 1) if end_frame >= 0 else total_f - 1
            est_frames = max(1, ef - start_frame + 1)
        per_frame = (1.8 if enhance else 0.35) if gpu_mode == "cpu" else (0.18 if enhance else 0.06)
        eta = max(2, int(est_frames * per_frame))

        job = {
            "id": jid, "status": "queued", "progress": 0, "mode": "faceswap",
            "kind": "video" if is_video else "image",
            "model": "GHOST-256" + (" + GFPGAN v1.4" if enhance else ""),
            "prompt": f"Face Swap ({'video' if is_video else 'photo'}): {pre['target_name'][:60]}",
            "adult_mode": False, "safety_checker": True, "classifier_required": True,
            "needs_safety_install": False, "ai_edited": True,
            "frames": est_frames, "eta_s": eta, "started": time.time(), "error": "", "item": None,
        }
        self.media.jobs[jid] = job
        self.db.audit(agent_name, "faceswap", {
            "id": jid, "kind": job["kind"], "enhance": enhance, "source_kind": pre["source_kind"],
            "start_frame": start_frame, "end_frame": end_frame, "gpu_mode": gpu_mode,
        }, "queued")

        async def run():
            job["status"] = "running"; job["progress"] = 5
            fpath = None
            verified = False
            try:
                clf = await asyncio.to_thread(MS.ensure_classifier, idir)
                if not clf["ready"]:
                    job["needs_safety_install"] = True
                    raise RuntimeError(MS.refusal_message(clf["reason"]))

                # 1. Source face check (NSFW + minor)
                s_chk = await asyncio.to_thread(self._check_media_safe, src, role="source", is_video=False, idir=idir, delete=False)
                if s_chk["discarded"]:
                    job["status"] = "discarded"; job["error"] = s_chk["reason"]
                    job["needs_safety_install"] = bool(s_chk.get("classifier_unavailable"))
                    self.db.audit(agent_name, "faceswap_check", {"id": jid, "role": "source", "classifier": s_chk["classifier"]}, "discarded", s_chk["reason"])
                    return
                job["progress"] = 12

                # 2. Target photo or video check (NSFW + minor; sampled frames for video)
                t_chk = await asyncio.to_thread(self._check_media_safe, tgt, role="target", is_video=is_video, idir=idir, delete=False)
                if t_chk["discarded"]:
                    job["status"] = "discarded"; job["error"] = t_chk["reason"]
                    job["needs_safety_install"] = bool(t_chk.get("classifier_unavailable"))
                    self.db.audit(agent_name, "faceswap_check", {
                        "id": jid, "role": "target", "video": is_video,
                        "classifier": t_chk["classifier"], "frames_checked": t_chk.get("frames_checked", []),
                    }, "discarded", t_chk["reason"])
                    return
                job["progress"] = 20

                # 3. Run ONNX face swap into private pending directory
                pending = self.media.root / "pending"
                pending.mkdir(parents=True, exist_ok=True)
                ext = ".mp4" if is_video else (tgt.suffix.lower() if tgt.suffix.lower() in (".png", ".jpg", ".jpeg") else ".png")
                fname = f"{jid}{ext}"
                fpath = pending / fname

                def on_prog(m):
                    done = int(m.get("done") or 0)
                    tot = max(1, int(m.get("total") or 1))
                    job["progress"] = min(90, 20 + int(70 * done / tot))
                    job["eta_s"] = int(m.get("eta_s") or 0)

                payload = (
                    {"action": "swap_video", "source": str(src), "target": str(tgt), "output": str(fpath),
                     "start_frame": start_frame, "end_frame": end_frame, "enhance": enhance}
                    if is_video else
                    {"action": "swap_image", "source": str(src), "target": str(tgt), "output": str(fpath),
                     "enhance": enhance}
                )
                wres = await asyncio.to_thread(request, idir, payload, gpu_mode=gpu_mode, device_id=dev_id, on_progress=on_prog)
                ensure_watermark_and_metadata(fpath, is_video=is_video, already_watermarked=(_WORKER_HOOK is None))
                job["progress"] = 94

                # 4. Output safety check (NSFW + minor; sampled frames for video)
                o_chk = await asyncio.to_thread(self._check_media_safe, fpath, role="output", is_video=is_video, idir=idir, delete=True)
                if o_chk["discarded"]:
                    fpath.unlink(missing_ok=True)
                    job["status"] = "discarded"; job["error"] = o_chk["reason"]
                    job["needs_safety_install"] = bool(o_chk.get("classifier_unavailable"))
                    self.db.audit(agent_name, "faceswap_output_check", {
                        "id": jid, "video": is_video, "classifier": o_chk["classifier"],
                        "frames_checked": o_chk.get("frames_checked", []),
                        "flagged_frame": (o_chk.get("details") or {}).get("frame"),
                    }, "discarded", o_chk["reason"])
                    return

                # 5. Publish to shared gallery
                os.replace(fpath, self.media.root / fname)
                verified = True
                item = {
                    "id": jid, "file": fname, "url": f"/api/media/file/{fname}",
                    "kind": "video" if is_video else "image", "mode": "faceswap",
                    "model": job["model"], "family": "ghost", "prompt": job["prompt"],
                    "seed": 0, "width": vinfo.get("width", 0), "height": vinfo.get("height", 0),
                    "adult_mode": False, "ai_edited": True, "created": time.time(),
                }
                gal = self.media._load_gallery(); gal.insert(0, item); self.media._save_gallery(gal)
                job["item"] = item; job["progress"] = 100; job["status"] = "done"
                job["provider"] = wres.get("provider", "")
                self.db.audit(agent_name, "faceswap", {
                    "id": jid, "file": fname, "kind": item["kind"], "enhance": enhance,
                    "provider": job["provider"], "frames_checked": o_chk.get("frames_checked", []),
                }, "ok")
            except Exception as e:
                job["status"] = "error"; job["error"] = str(e)
                self.db.audit(agent_name, "faceswap", {"id": jid}, "error", str(e)[:300])
            finally:
                if fpath is not None and not verified:
                    try:
                        fpath.unlink(missing_ok=True)
                    except OSError:
                        pass

        asyncio.create_task(run())
        return {"ok": True, "job": job}
