"""Jiv 1.13.0: Offline ONNX Face Swap worker (GHOST 256 + YuNet + ArcFace + optional GFPGAN v1.4).

Runs inside Jiv's ComfyUI Python environment. Communicates via JSON lines on a dedicated fd
so library logs on stdout/stderr never corrupt the protocol.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, time, traceback
from pathlib import Path

PROTO = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
sys.stdout = sys.stderr

WATERMARK_TEXT = "AI-edited"
SOFTWARE_TAG = "Jiv Desktop 1.13.0"
DESCRIPTION_TAG = "AI-edited face swap generated locally with Jiv Desktop"
IPTC_AI_TYPE = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"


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


def draw_watermark_bgr(frame_bgr):
    """Draw a permanent, clearly legible 'AI-edited' pill in the bottom-right corner."""
    import cv2
    h, w = frame_bgr.shape[:2]
    out = frame_bgr.copy()
    scale = max(0.5, min(1.4, min(w, h) / 720.0))
    thickness = max(1, int(round(scale * 2)))
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, th), base = cv2.getTextSize(WATERMARK_TEXT, font, scale, thickness)
    pad_x = max(8, int(round(10 * scale)))
    pad_y = max(6, int(round(7 * scale)))
    margin = max(10, int(round(14 * scale)))
    x2 = max(tw + 2 * pad_x, w - margin)
    y2 = max(th + base + 2 * pad_y, h - margin)
    x1 = max(0, x2 - tw - 2 * pad_x)
    y1 = max(0, y2 - th - base - 2 * pad_y)
    overlay = out.copy()
    cv2.rectangle(overlay, (x1, y1), (x2, y2), (16, 16, 20), -1)
    cv2.addWeighted(overlay, 0.72, out, 0.28, 0, out)
    cv2.rectangle(out, (x1, y1), (x2, y2), (48, 48, 220), 1)
    tx = x1 + pad_x
    ty = y2 - pad_y - base // 2
    cv2.putText(out, WATERMARK_TEXT, (tx, ty), font, scale, (255, 255, 255), thickness, cv2.LINE_AA)
    return out


def save_image_with_metadata(frame_bgr, out_path: Path):
    """Save PNG or JPEG with EXIF/XMP/PNG AI-edited metadata."""
    import cv2
    from PIL import Image, PngImagePlugin
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    im = Image.fromarray(rgb)
    xmp = _xmp_packet()
    ext = out_path.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        exif = im.getexif()
        exif[0x010E] = DESCRIPTION_TAG  # ImageDescription
        exif[0x0131] = SOFTWARE_TAG     # Software
        exif[0x9286] = f"ASCII\x00\x00\x00{DESCRIPTION_TAG}"  # UserComment
        im.save(out_path, format="JPEG", quality=93, exif=exif.tobytes())
        _inject_jpeg_xmp(out_path, xmp)
    else:
        meta = PngImagePlugin.PngInfo()
        meta.add_text("Software", SOFTWARE_TAG)
        meta.add_text("Description", DESCRIPTION_TAG)
        meta.add_text("AI-Edited", "true")
        meta.add_itxt("XML:com.adobe.xmp", xmp.decode("utf-8"))
        im.save(out_path, format="PNG", pnginfo=meta)


def _inject_jpeg_xmp(jpg_path: Path, xmp: bytes):
    raw = jpg_path.read_bytes()
    if not raw.startswith(b"\xff\xd8"):
        return
    payload = b"http://ns.adobe.com/xap/1.0/\x00" + xmp
    seg = b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload
    jpg_path.write_bytes(raw[:2] + seg + raw[2:])


def _verify_sha256(path: Path, expected: str):
    if not expected:
        return
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    if h.hexdigest() != expected:
        raise RuntimeError(f"Face swap model file is corrupt: {path.name}")


def _providers_for(gpu_mode: str, device_id: int):
    import onnxruntime as ort
    avail = ort.get_available_providers()
    mode = (gpu_mode or "auto").lower()
    if mode == "cpu":
        return ["CPUExecutionProvider"]
    out: list = []
    if "DmlExecutionProvider" in avail:
        out.append(("DmlExecutionProvider", {"device_id": int(device_id)}))
    if "CUDAExecutionProvider" in avail:
        out.append(("CUDAExecutionProvider", {"device_id": int(device_id)}))
    out.append("CPUExecutionProvider")
    return out


class FaceSwapEngine:
    # Standard 5-point landmark templates (right_eye, left_eye, nose, right_mouth, left_mouth)
    TPL_ARCFACE_112 = [
        [38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366],
        [41.5493, 92.3655], [70.7299, 92.2041],
    ]
    TPL_GHOST_256 = [
        [0.35473214 * 256, 0.45658929 * 256], [0.64526786 * 256, 0.45658929 * 256],
        [0.50000000 * 256, 0.63071429 * 256], [0.37097589 * 256, 0.82469196 * 256],
        [0.62902411 * 256, 0.82469196 * 256],
    ]
    TPL_FFHQ_512 = [
        [192.98138, 239.94708], [318.90277, 240.19360], [256.63416, 314.01935],
        [201.26117, 371.41043], [313.08905, 371.15118],
    ]

    def __init__(self, root: Path, manifest: dict, gpu_mode: str = "auto", device_id: int = 0):
        import cv2, numpy as np, onnxruntime as ort
        self.cv2, self.np, self.ort = cv2, np, ort
        self.root = Path(root)
        self.providers = _providers_for(gpu_mode, device_id)
        for f in manifest.get("core", []):
            p = self.root / f["file"]
            if not p.is_file():
                raise RuntimeError(f"Face swap model file is missing: {f['file']}")
            _verify_sha256(p, f.get("sha256", ""))

        # OpenCV YuNet face detector (reads bytes directly for Unicode Windows path safety)
        det_bytes = np.frombuffer((self.root / "face_detection_yunet_2023mar.onnx").read_bytes(), dtype=np.uint8)
        self.det = cv2.FaceDetectorYN.create("onnx", det_bytes, np.empty(0, dtype=np.uint8), (320, 320), 0.55, 0.3, 5000)

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self.arcface = self._load_session(self.root / "arcface_w600k_r50.onnx", opts)
        self.converter = self._load_session(self.root / "arcface_converter_ghost.onnx", opts)
        self.ghost = self._load_session(self.root / "ghost_1_256.onnx", opts)
        self.enhancer = None
        self.enhancer_manifest = manifest.get("enhancer", [])
        self.active_provider = self.ghost.get_providers()[0]

        self._mask_256 = self._soft_mask(256)
        self._mask_512 = self._soft_mask(512)

    def _load_session(self, path: Path, opts):
        try:
            return self.ort.InferenceSession(str(path), sess_options=opts, providers=self.providers)
        except Exception:
            return self.ort.InferenceSession(str(path), sess_options=opts, providers=["CPUExecutionProvider"])

    def _ensure_enhancer(self):
        if self.enhancer is not None:
            return self.enhancer
        if not self.enhancer_manifest:
            raise RuntimeError("Face enhancer (GFPGAN v1.4) is not configured.")
        f = self.enhancer_manifest[0]
        p = self.root / f["file"]
        if not p.is_file():
            raise RuntimeError("Face enhancer (GFPGAN v1.4) is not installed. Install it in Setup Center.")
        _verify_sha256(p, f.get("sha256", ""))
        opts = self.ort.SessionOptions()
        opts.log_severity_level = 3
        self.enhancer = self._load_session(p, opts)
        return self.enhancer

    def _soft_mask(self, size: int):
        cv2, np = self.cv2, self.np
        m = np.zeros((size, size), dtype=np.float32)
        pad = int(size * 0.12)
        cv2.ellipse(m, (size // 2, size // 2), (size // 2 - pad, size // 2 - int(pad * 0.85)), 0, 0, 360, 1.0, -1)
        k = max(15, (size // 8) | 1)
        m = cv2.GaussianBlur(m, (k, k), 0)
        return m[..., None]

    def detect_faces(self, bgr):
        h, w = bgr.shape[:2]
        self.det.setInputSize((w, h))
        _, faces = self.det.detect(bgr)
        if faces is None or len(faces) == 0:
            return []
        # Sort largest face area first
        rows = []
        for f in faces:
            x, y, fw, fh = [float(v) for v in f[:4]]
            kps = self.np.array([[f[4], f[5]], [f[6], f[7]], [f[8], f[9]], [f[10], f[11]], [f[12], f[13]]], dtype=self.np.float32)
            rows.append({"bbox": (x, y, fw, fh), "area": fw * fh, "score": float(f[14]), "kps": kps})
        rows.sort(key=lambda r: r["area"], reverse=True)
        return rows

    def _align(self, bgr, kps, tpl, size):
        cv2, np = self.cv2, self.np
        dst = np.array(tpl, dtype=np.float32)
        M, _ = cv2.estimateAffinePartial2D(kps, dst, method=cv2.RANSAC, ransacReprojThreshold=100)
        if M is None:
            M, _ = cv2.estimateAffinePartial2D(kps, dst, method=cv2.LMEDS)
        if M is None:
            raise RuntimeError("Could not align facial landmarks.")
        crop = cv2.warpAffine(bgr, M, (size, size), borderMode=cv2.BORDER_REPLICATE)
        return crop, M

    def source_embedding(self, bgr):
        np = self.np
        faces = self.detect_faces(bgr)
        if not faces:
            raise RuntimeError("No face detected in the source image.")
        crop, _ = self._align(bgr, faces[0]["kps"], self.TPL_ARCFACE_112, 112)
        rgb = crop[:, :, ::-1].astype(np.float32)
        inp = ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
        emb = self.arcface.run(None, {self.arcface.get_inputs()[0].name: inp})[0].astype(np.float32)
        conv = self.converter.run(None, {self.converter.get_inputs()[0].name: emb})[0].astype(np.float32)
        norm = float(np.linalg.norm(conv))
        if norm > 0:
            conv = conv / norm
        return conv

    def _paste_back(self, base_bgr, crop_bgr, M, mask):
        cv2, np = self.cv2, self.np
        h, w = base_bgr.shape[:2]
        inv_M = cv2.invertAffineTransform(M)
        warped = cv2.warpAffine(crop_bgr, inv_M, (w, h), borderMode=cv2.BORDER_REPLICATE)
        wmask = cv2.warpAffine(mask, inv_M, (w, h))
        if wmask.ndim == 2:
            wmask = wmask[..., None]
        blended = warped.astype(np.float32) * wmask + base_bgr.astype(np.float32) * (1.0 - wmask)
        return np.clip(blended, 0, 255).astype(np.uint8)

    def _enhance_face(self, bgr, kps, weight=0.8):
        np = self.np
        sess = self._ensure_enhancer()
        crop, M = self._align(bgr, kps, self.TPL_FFHQ_512, 512)
        rgb = crop[:, :, ::-1].astype(np.float32)
        inp = ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
        out = sess.run(None, {sess.get_inputs()[0].name: inp})[0][0]
        out_rgb = np.clip((out.transpose(1, 2, 0) + 1.0) * 127.5, 0, 255).astype(np.uint8)
        out_bgr = out_rgb[:, :, ::-1]
        pasted = self._paste_back(bgr, out_bgr, M, self._mask_512)
        return np.clip(pasted.astype(np.float32) * weight + bgr.astype(np.float32) * (1.0 - weight), 0, 255).astype(np.uint8)

    def swap_frame(self, target_bgr, src_emb, enhance=False):
        np = self.np
        faces = self.detect_faces(target_bgr)
        if not faces:
            return target_bgr, 0
        out = target_bgr.copy()
        # Swap primary (largest) face
        f = faces[0]
        crop, M = self._align(out, f["kps"], self.TPL_GHOST_256, 256)
        rgb = crop[:, :, ::-1].astype(np.float32)
        inp = ((rgb / 127.5) - 1.0).transpose(2, 0, 1)[None, ...]
        swapped = self.ghost.run(None, {"target": inp, "source": src_emb})[0][0]
        sw_rgb = np.clip((swapped.transpose(1, 2, 0) + 1.0) * 127.5, 0, 255).astype(np.uint8)
        sw_bgr = sw_rgb[:, :, ::-1]
        out = self._paste_back(out, sw_bgr, M, self._mask_256)
        if enhance:
            out = self._enhance_face(out, f["kps"])
        return out, 1

    def swap_image(self, source_path, target_path, output_path, enhance=False):
        cv2 = self.cv2
        src = cv2.imread(str(source_path))
        if src is None:
            raise RuntimeError("Could not read source image.")
        tgt = cv2.imread(str(target_path))
        if tgt is None:
            raise RuntimeError("Could not read target image.")
        emb = self.source_embedding(src)
        res, n = self.swap_frame(tgt, emb, enhance=enhance)
        if n == 0:
            raise RuntimeError("No face detected in the target image.")
        res = draw_watermark_bgr(res)
        save_image_with_metadata(res, Path(output_path))
        return {"faces_swapped": n, "provider": self.active_provider, "output": str(output_path)}

    def preview_video_frame(self, source_path, target_path, output_path, frame_index=0, enhance=False):
        cv2 = self.cv2
        src = cv2.imread(str(source_path))
        if src is None:
            raise RuntimeError("Could not read source image.")
        cap = cv2.VideoCapture(str(target_path))
        if not cap.isOpened():
            raise RuntimeError("Could not open target video.")
        try:
            total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            idx = max(0, min(int(frame_index), max(0, total - 1))) if total > 0 else max(0, int(frame_index))
            if idx > 0:
                cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError("Could not decode the requested video frame.")
        finally:
            cap.release()
        emb = self.source_embedding(src)
        res, n = self.swap_frame(frame, emb, enhance=enhance)
        res = draw_watermark_bgr(res)
        save_image_with_metadata(res, Path(output_path))
        return {"faces_swapped": n, "frame": idx, "provider": self.active_provider, "output": str(output_path)}

    def swap_video(self, source_path, target_path, output_path, start_frame=0, end_frame=-1, enhance=False):
        cv2 = self.cv2
        src = cv2.imread(str(source_path))
        if src is None:
            raise RuntimeError("Could not read source image.")
        emb = self.source_embedding(src)
        cap = cv2.VideoCapture(str(target_path))
        if not cap.isOpened():
            raise RuntimeError("Could not open target video.")
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        if fps <= 0 or fps > 240:
            fps = 25.0
        total_in = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        sf = max(0, int(start_frame or 0))
        ef = int(end_frame) if end_frame is not None and int(end_frame) >= 0 else (total_in - 1 if total_in > 0 else 10**9)
        if total_in > 0:
            ef = min(ef, total_in - 1)
        if ef < sf:
            cap.release()
            raise RuntimeError("End frame must be greater than or equal to start frame.")

        out_path = Path(output_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        expected = max(1, (ef - sf + 1) if total_in > 0 else 1)

        with tempfile.TemporaryDirectory() as tmp:
            raw_mp4 = Path(tmp) / "raw_swap.mp4"
            fourcc = cv2.VideoWriter_fourcc(*"mp4v")
            writer = cv2.VideoWriter(str(raw_mp4), fourcc, fps, (w, h))
            if not writer.isOpened():
                cap.release()
                raise RuntimeError("Could not open video writer.")
            done = 0
            swapped_frames = 0
            t0 = time.time()
            try:
                if sf > 0:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, sf)
                idx = sf
                while idx <= ef:
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        break
                    res, n = self.swap_frame(frame, emb, enhance=enhance)
                    if n > 0:
                        swapped_frames += 1
                    res = draw_watermark_bgr(res)
                    writer.write(res)
                    done += 1
                    idx += 1
                    if done == 1 or done % 3 == 0 or idx > ef:
                        dt = max(0.001, time.time() - t0)
                        rate = done / dt
                        rem = max(0, expected - done)
                        PROTO.write(json.dumps({
                            "progress": True, "done": done, "total": max(done, expected),
                            "fps": round(rate, 2), "eta_s": int(rem / rate) if rate > 0 else 0,
                        }) + "\n")
            finally:
                writer.release()
                cap.release()

            if done == 0:
                raise RuntimeError("No video frames were processed.")

            self._mux_audio_and_metadata(raw_mp4, Path(target_path), out_path, sf / fps, done / fps)

        return {"frames": done, "swapped_frames": swapped_frames, "fps": fps,
                "provider": self.active_provider, "output": str(out_path)}

    def _mux_audio_and_metadata(self, raw_mp4: Path, orig_video: Path, out_path: Path, start_s: float, dur_s: float):
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            cmd = [
                ffmpeg, "-y", "-loglevel", "error",
                "-i", str(raw_mp4),
                "-ss", f"{start_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(orig_video),
                "-map", "0:v:0", "-map", "1:a?",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "20",
                "-c:a", "aac", "-shortest",
                "-movflags", "+faststart",
                "-metadata", f"title={WATERMARK_TEXT}",
                "-metadata", f"comment={DESCRIPTION_TAG}",
                "-metadata", f"description={DESCRIPTION_TAG}",
                "-metadata", f"encoder={SOFTWARE_TAG} ({WATERMARK_TEXT})",
                str(out_path),
            ]
            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return
            # Fallback: copy video stream if libx264 is unavailable
            cmd2 = [
                ffmpeg, "-y", "-loglevel", "error",
                "-i", str(raw_mp4),
                "-ss", f"{start_s:.3f}", "-t", f"{dur_s:.3f}", "-i", str(orig_video),
                "-map", "0:v:0", "-map", "1:a?",
                "-c:v", "copy", "-c:a", "aac", "-shortest",
                "-movflags", "+faststart",
                "-metadata", f"title={WATERMARK_TEXT}",
                "-metadata", f"comment={DESCRIPTION_TAG}",
                "-metadata", f"description={DESCRIPTION_TAG}",
                "-metadata", f"encoder={SOFTWARE_TAG} ({WATERMARK_TEXT})",
                str(out_path),
            ]
            r2 = subprocess.run(cmd2, capture_output=True, text=True)
            if r2.returncode == 0 and out_path.is_file() and out_path.stat().st_size > 0:
                return
        # Final fallback if ffmpeg is missing: copy raw_mp4 and append a standard MP4 free/uuid metadata box
        shutil.copyfile(raw_mp4, out_path)
        _append_mp4_xmp_uuid(out_path)


def _append_mp4_xmp_uuid(mp4_path: Path):
    # Adobe standard XMP UUID box for ISO BMFF / MP4: BE7ACFCB-97A9-42E8-9C71-999491E3AFAC
    xmp_uuid = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
    payload = xmp_uuid + _xmp_packet()
    box = (len(payload) + 8).to_bytes(4, "big") + b"uuid" + payload
    with mp4_path.open("ab") as f:
        f.write(box)


def main():
    root = Path(sys.argv[1])
    gpu_mode = sys.argv[2] if len(sys.argv) > 2 else "auto"
    device_id = int(sys.argv[3]) if len(sys.argv) > 3 else 0
    manifest = json.loads((root / "manifest.json").read_text("utf-8"))
    eng = FaceSwapEngine(root, manifest, gpu_mode=gpu_mode, device_id=device_id)
    PROTO.write(json.dumps({"ok": True, "ready": True, "provider": eng.active_provider}) + "\n")
    for line in sys.stdin:
        try:
            req = json.loads(line)
            act = req.get("action")
            if act == "ping":
                res = {"ready": True, "provider": eng.active_provider}
            elif act == "swap_image":
                res = eng.swap_image(req["source"], req["target"], req["output"], enhance=bool(req.get("enhance")))
            elif act == "preview_video":
                res = eng.preview_video_frame(req["source"], req["target"], req["output"],
                                              frame_index=int(req.get("frame", 0)), enhance=bool(req.get("enhance")))
            elif act == "swap_video":
                res = eng.swap_video(req["source"], req["target"], req["output"],
                                     start_frame=int(req.get("start_frame", 0)),
                                     end_frame=int(req.get("end_frame", -1)),
                                     enhance=bool(req.get("enhance")))
            else:
                raise RuntimeError(f"Unknown faceswap action: {act}")
            PROTO.write(json.dumps({"ok": True, "result": res}) + "\n")
        except Exception as e:
            traceback.print_exc()
            PROTO.write(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}) + "\n")


if __name__ == "__main__":
    main()
