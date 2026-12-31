"""Chat attachments: stored in <data>/uploads/<id>/, text extracted once for the model.
1.19.0: universal safe offline file reading via jiv.file_reader (archives, documents, spreadsheets,
presentations, ebooks, emails, code, images with metadata/OCR, audio/video via faster-whisper,
binary magic/hash/hex inspection, large-file chunking & local retrieval, encrypted file unlock)."""
import json, mimetypes, re, time, uuid
from pathlib import Path
from .config import data_dir
from . import file_reader as FR

MAX_UPLOAD = FR.MAX_UPLOAD
IMAGE_EXT = FR.IMAGE_EXT
TEXT_EXT = FR.TEXT_EXT
VISION_HINTS = ("llava", "bakllava", "vision", "-vl", "vl:", "qwen2.5vl", "qwen2-vl", "qwen3-vl", "moondream", "minicpm-v",
                "gemma3", "llama4", "mistral-small3.1", "mistral-small3.2", "granite3.2-vision", "pixtral", "gpt-4o", "gpt-4.1",
                "gpt-5", "claude", "gemini")

def uploads_dir():
    p = data_dir() / "uploads"; p.mkdir(parents=True, exist_ok=True); return p

def safe_name(name):
    name = Path(str(name or "file").replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ()\[\]]+", "_", name).strip(" .") or "file"
    return name[:120]

def kind_of(name):
    return FR.detect_kind(name)

_xml_text = FR._xml_text
extract_docx = FR.extract_docx
extract_pptx = FR.extract_pptx
extract_xlsx = FR.extract_xlsx
extract_pdf = FR.extract_pdf

def extract_text(path, kind, password=None, upload_dir=None):
    txt, err, _extra = FR.extract_any(Path(path), kind, password=password, upload_dir=upload_dir)
    return txt, err

def _finalize_extraction(d: Path, meta: dict, password=None):
    fpath = d / meta["name"]
    kind = meta["kind"]
    if kind == "image":
        info = FR.inspect_image(fpath)
        meta["image_info"] = {k: v for k, v in info.items() if k != "ocr_text"}
        if info.get("ocr_text"):
            meta["ocr_text"] = info["ocr_text"]
        meta["status"] = "ready"
        return meta

    text_out, err, extra = FR.extract_any(fpath, kind, password=password, upload_dir=d)
    (d / "text.txt").write_text(text_out, encoding="utf-8")
    meta.update(chars=len(text_out), error=err, preview=text_out[:300])
    meta["needs_password"] = bool(extra.get("needs_password"))
    if extra.get("safety_blocked"):
        meta["safety_blocked"] = True
    if extra.get("archive_files") is not None:
        meta["archive_files"] = extra["archive_files"]
    if extra.get("uncompressed_bytes") is not None:
        meta["uncompressed_bytes"] = extra["uncompressed_bytes"]
    if extra.get("language"):
        meta["language"] = extra["language"]
    if extra.get("frames"):
        meta["frames"] = extra["frames"]

    ch = FR.build_chunks(text_out)
    if ch:
        (d / "chunks.json").write_text(json.dumps(ch), encoding="utf-8")
        meta["chunk_count"] = len(ch)
        meta["summary"] = FR.summarize_text(meta["name"], kind, text_out, extra)
    else:
        cp = d / "chunks.json"
        if cp.exists(): cp.unlink()
        meta["chunk_count"] = 0
        if text_out:
            meta["summary"] = FR.summarize_text(meta["name"], kind, text_out, extra)

    if meta["needs_password"]:
        meta["status"] = "needs_password"
    elif err and not text_out:
        meta["status"] = "error"
    else:
        meta["status"] = "ready"
    return meta

def save(filename, data: bytes, password=None):
    if len(data) > MAX_UPLOAD:
        raise ValueError("file too large (max 50 MB)")
    name = safe_name(filename); uid = uuid.uuid4().hex[:12]
    d = uploads_dir() / uid; d.mkdir(parents=True)
    (d / name).write_bytes(data)
    kind = kind_of(name)
    meta = {
        "id": uid, "name": name, "size": len(data), "kind": kind, "created": time.time(),
        "mime": IMAGE_EXT.get(Path(name).suffix.lower()) or mimetypes.guess_type(name)[0] or "application/octet-stream",
    }
    _finalize_extraction(d, meta, password=password)
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return meta

def unlock(uid, password: str):
    """Re-extract a password-protected archive or PDF with the user-supplied password (never persisted)."""
    m = get(uid)
    if not m: raise ValueError("Upload not found.")
    if not password: raise ValueError("Please enter a password.")
    d = uploads_dir() / m["id"]
    _finalize_extraction(d, m, password=password)
    (d / "meta.json").write_text(json.dumps(m), encoding="utf-8")
    return m

def get(uid):
    if not re.fullmatch(r"[0-9a-f]{12}", str(uid or "")): return None
    p = uploads_dir() / uid / "meta.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

def find(ref):
    """Upload by id, or by file name (newest first)."""
    m = get(ref)
    if m: return m
    ref = str(ref or "").strip().lower()
    best = None
    for d in uploads_dir().iterdir():
        mp = d / "meta.json"
        if mp.exists():
            mm = json.loads(mp.read_text(encoding="utf-8"))
            if mm["name"].lower() == ref and (not best or mm["created"] > best["created"]): best = mm
    return best

def file_path(meta): return uploads_dir() / meta["id"] / meta["name"]

def frame_paths(meta):
    d = uploads_dir() / meta["id"] / "frames"
    return [d / f for f in (meta.get("frames") or []) if (d / f).exists()]

def text(meta):
    p = uploads_dir() / meta["id"] / "text.txt"
    return p.read_text(encoding="utf-8") if p.exists() else ""

def chunks(meta):
    p = uploads_dir() / meta["id"] / "chunks.json"
    if not p.exists(): return []
    try: return json.loads(p.read_text(encoding="utf-8"))
    except Exception: return []

def retrieve(meta, query: str, top_k: int = 3):
    return FR.search_chunks(chunks(meta), query, top_k=top_k)

def is_vision_model(model):
    m = (model or "").lower()
    return any(h in m for h in VISION_HINTS)

def context_block(meta, budget, query=None):
    """Text the model sees for one attachment, cut to budget characters with a clear note."""
    head = f"[Attached file: {meta['name']} (id {meta['id']}, {meta['kind']}, {meta['size']:,} bytes)]"
    t = text(meta)
    if meta.get("needs_password"):
        return f"{head}\n(Note: {meta.get('error') or 'This file is password-protected.'})"
    if meta.get("error"):
        if t:
            return f"{head}\n(Note: {meta['error']})\n{t[:max(0, budget)]}\n[End of {meta['name']}]"
        return f"{head}\n(Note: {meta['error']})"
    n = len(t)
    if n <= budget:
        return f"{head}\n{t}\n[End of {meta['name']}]"
    if query and meta.get("chunk_count"):
        hits = retrieve(meta, query, top_k=3)
        if hits:
            summary = meta.get("summary") or ""
            body = "\n\n".join(f"--- Relevant excerpt #{h['index'] + 1} (chars {h['start']}-{h['end']}) ---\n{h['text']}" for h in hits)
            body = body[:max(0, budget)]
            return (f"{head}\nSummary: {summary}\n{body}\n"
                    f"[NOTE: this file is {n:,} characters ({meta['chunk_count']} chunks); showing the most relevant excerpts. "
                    f"Use read_file with path \"{meta['id']}\" and offset to read more.]")
    return (f"{head}\n{t[:max(0, budget)]}\n[NOTE: this file is {n:,} characters; only the first {budget:,} are shown above "
            f"because the model's context is small. Use read_file with path \"{meta['id']}\" and offset {budget} to read more.]")
