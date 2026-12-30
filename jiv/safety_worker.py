"""Offline output-safety worker. Runs inside Jiv's ComfyUI Python environment."""
import hashlib, json, os, sys, traceback
from pathlib import Path

# Keep the protocol stream separate from anything libraries print.
PROTO = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", buffering=1)
os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
sys.stdout = sys.stderr
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

NAME = "Falconsai/nsfw_image_detection + dima806/fairface_age_image_detection + OpenCV YuNet"
MINOR_LABELS = {"0-2", "3-9", "10-19"}


def sample_indices(count, every=5):
    if count <= 0:
        raise ValueError("No video frames could be decoded.")
    every = max(1, int(every))
    idx = list(range(0, count, every))
    if idx[-1] != count - 1:
        idx.append(count - 1)
    return idx


class Classifier:
    def __init__(self, root, manifest):
        import torch, cv2, numpy as np
        from PIL import Image
        from transformers import ViTForImageClassification, ViTImageProcessor
        self.torch, self.cv2, self.np, self.Image = torch, cv2, np, Image
        root = Path(root)
        for group, files in manifest.items():
            for f in files:
                p = root / group / f["file"]
                h = hashlib.sha256()
                with p.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                if h.hexdigest() != f["sha256"]:
                    raise RuntimeError(f"Safety classifier file is corrupt: {group}/{f['file']}")
        self.models = {}
        for k in ("nsfw", "age"):
            d = str(root / k)
            proc = ViTImageProcessor.from_pretrained(d, local_files_only=True)
            model = ViTForImageClassification.from_pretrained(d, local_files_only=True, use_safetensors=True)
            model.eval()
            model.to("cpu")
            self.models[k] = (proc, model)
        # Read detector bytes ourselves so non-ASCII Windows paths work.
        data = np.frombuffer((root / "face" / "face_detection_yunet_2023mar.onnx").read_bytes(), dtype=np.uint8)
        self.det = cv2.FaceDetectorYN.create("onnx", data, np.empty(0, dtype=np.uint8), (320, 320), 0.65, 0.3, 5000)

    def predict(self, key, images):
        proc, model = self.models[key]
        with self.torch.inference_mode():
            out = model(**proc(images=images, return_tensors="pt")).logits.softmax(-1)
        labels = model.config.id2label
        return [{str(labels[i]): float(v) for i, v in enumerate(row)} for row in out.tolist()]

    def image(self, im):
        np, cv2 = self.np, self.cv2
        im = im.convert("RGB")
        nsfw = self.predict("nsfw", [im])[0]["nsfw"]
        bgr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)
        w, h = im.size
        self.det.setInputSize((w, h))
        _, faces = self.det.detect(bgr)
        crops = []
        if faces is not None:
            for f in faces:
                x, y, fw, fh = [float(v) for v in f[:4]]
                mx, my = fw * 0.25, fh * 0.25
                box = (max(0, int(x - mx)), max(0, int(y - my)), min(w, int(x + fw + mx)), min(h, int(y + fh + my)))
                if box[2] > box[0] and box[3] > box[1]:
                    crops.append(im.crop(box))
        # Also check the whole frame so illustrated faces missed by the detector are still assessed.
        ages = self.predict("age", crops + [im])
        scores = []
        minor = False
        for probs in ages:
            score = sum(probs[l] for l in MINOR_LABELS)
            top = max(probs, key=probs.get)
            scores.append(score)
            if score >= 0.5 or top in MINOR_LABELS:
                minor = True
        return {"nsfw_score": float(nsfw), "minor_suspected": bool(minor), "minor_score": float(max(scores)),
                "faces": len(crops), "est_age": None, "classifier": NAME}

    def check(self, path, video=False, every=5):
        from PIL import ImageOps
        Image = self.Image
        p = Path(path)
        results = []

        def add(index, im):
            r = self.image(im)
            r["frame"] = index
            results.append(r)
            return r

        pil = None
        try:
            pil = Image.open(p)
        except Exception:
            if not video:
                raise
        if pil is not None:
            with pil:
                count = int(getattr(pil, "n_frames", 1))
                if video or count > 1:
                    total = count
                    for i in sample_indices(total, every):
                        pil.seek(i)
                        add(i, pil.convert("RGB"))
                else:
                    total = 1
                    add(0, ImageOps.exif_transpose(pil).convert("RGB"))
        else:
            cv2 = self.cv2
            cap = cv2.VideoCapture(str(p))
            if not cap.isOpened():
                raise RuntimeError("Video could not be decoded for the safety check.")
            # Keep only candidate frames lazily: retain previous decoded frame so the final frame is known.
            total = 0
            last = None
            last_checked = False
            try:
                while True:
                    ok, frame = cap.read()
                    if not ok:
                        break
                    if total % max(1, int(every)) == 0:
                        im = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                        add(total, im)
                        last_checked = True
                    else:
                        last = frame
                        last_checked = False
                    total += 1
                if total == 0:
                    raise RuntimeError("Video contains no decodable frames.")
                if not last_checked and last is not None:
                    add(total - 1, Image.fromarray(cv2.cvtColor(last, cv2.COLOR_BGR2RGB)))
            finally:
                cap.release()
        return {"frames": results, "total_frames": total}


def main():
    root = sys.argv[1]
    manifest = json.loads((Path(root) / "manifest.json").read_text("utf-8"))
    clf = Classifier(root, manifest)
    clf.image(clf.Image.new("RGB", (224, 224), (100, 140, 180)))
    PROTO.write(json.dumps({"ok": True, "ready": True}) + "\n")
    for line in sys.stdin:
        try:
            req = json.loads(line)
            if req.get("action") == "ping":
                res = {"ready": True}
            else:
                res = clf.check(req["path"], video=bool(req.get("video")), every=int(req.get("every", 5)))
            PROTO.write(json.dumps({"ok": True, "result": res}) + "\n")
        except Exception as e:
            traceback.print_exc()
            PROTO.write(json.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"}) + "\n")


if __name__ == "__main__":
    main()
