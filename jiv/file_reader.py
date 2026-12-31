"""Jiv 1.19.0 — Universal safe offline file reader.

Reads archives (zip, tar/gz/bz2/xz, 7z, rar, nested up to depth 3), documents (pdf, docx, doc,
odt, rtf, xlsx, xls, ods, csv, tsv, pptx, odp, epub, html, xml, json, yaml, ini, log, md, txt,
eml, msg, code), images (metadata + optional local OCR; vision models see raw pixels), audio/video
(v1.17 faster-whisper STT + ffmpeg keyframes), and unknown/binary files (magic bytes, size, SHA-256,
hex & printable strings preview).

Safety:
- Zip-bomb limits (max files, max uncompressed bytes, max compression ratio, max nesting depth)
- Zip-slip protection (canonical path check; rejects '..', absolute paths, drive letters, symlinks)
- Encrypted archives & PDFs ask the user for the password (never brute-forced)
- Never executes anything from uploads (no macros, scripts, or executables)
- Temp extraction always lives under <data_dir>/tmp_extract and is cleaned up in finally
"""
from __future__ import annotations

import bz2
import csv
import email
import email.policy
import gzip
import hashlib
import html as _html
import io
import json
import lzma
import math
import os
import re
import shutil
import struct
import subprocess
import tarfile
import uuid
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from pathlib import Path
from typing import Any

from .config import data_dir

# ---------------- safety limits ----------------
MAX_UPLOAD = 50 * 1024 * 1024               # 50 MB per uploaded file
MAX_ARCHIVE_FILES = 200                     # max entries extracted per archive
MAX_ARCHIVE_UNCOMPRESSED = 100 * 1024 * 1024  # 100 MB total uncompressed bytes
MAX_ARCHIVE_RATIO = 100.0                   # max uncompressed/compressed ratio (for >1 MB)
MAX_ARCHIVE_DEPTH = 3                       # max nested archive depth
MAX_SINGLE_EXTRACTED = 20 * 1024 * 1024     # 20 MB per inner file
MAX_EXTRACTED_TEXT = 2_000_000              # 2M chars cap per upload
CHUNK_THRESHOLD = 4000
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200

IMAGE_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
    ".tif": "image/tiff", ".tiff": "image/tiff",
    ".heic": "image/heic", ".heif": "image/heif",
}
ARCHIVE_EXT = {
    ".zip", ".7z", ".rar", ".tar", ".tgz", ".tbz2", ".txz", ".gz", ".bz2", ".xz",
}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".wma", ".opus", ".aiff", ".aif"}
VIDEO_EXT = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".wmv", ".flv", ".m4v"}
CODE_LANG = {
    ".py": "Python", ".js": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript (JSX)", ".jsx": "JavaScript (JSX)",
    ".java": "Java", ".kt": "Kotlin", ".c": "C", ".h": "C/C++ Header",
    ".cpp": "C++", ".hpp": "C++ Header", ".cc": "C++", ".cs": "C#",
    ".go": "Go", ".rs": "Rust", ".rb": "Ruby", ".php": "PHP", ".pl": "Perl",
    ".lua": "Lua", ".r": "R", ".m": "Objective-C/MATLAB", ".swift": "Swift",
    ".scala": "Scala", ".sh": "Shell", ".bash": "Bash", ".zsh": "Zsh",
    ".ps1": "PowerShell", ".bat": "Batch", ".cmd": "Batch",
    ".css": "CSS", ".scss": "SCSS", ".less": "Less", ".vue": "Vue", ".svelte": "Svelte",
    ".dart": "Dart", ".ex": "Elixir", ".exs": "Elixir", ".hs": "Haskell",
    ".ml": "OCaml", ".clj": "Clojure", ".sql": "SQL", ".tex": "LaTeX",
    ".dockerfile": "Dockerfile", ".makefile": "Makefile",
}
TEXT_EXT = set(""".txt .md .markdown .rst .csv .tsv .json .jsonl .log .html .htm .xml .yaml .yml
 .toml .ini .cfg .conf .env .svg .srt .vtt .gitignore""".split()) | set(CODE_LANG)
DOC_EXT = {".pdf", ".docx", ".doc", ".odt", ".rtf", ".xlsx", ".xls", ".ods", ".pptx", ".odp", ".epub", ".eml", ".msg"}


class ArchiveSafetyError(ValueError):
    """Raised on zip-slip, zip-bomb, or unsafe archive entries."""


class PasswordRequiredError(Exception):
    """Raised when an archive or PDF is encrypted and needs a user-supplied password."""


def detect_kind(filename: str) -> str:
    low = str(filename or "").lower()
    for multi in (".tar.gz", ".tar.bz2", ".tar.xz"):
        if low.endswith(multi):
            return "archive"
    ext = Path(low).suffix
    if ext in IMAGE_EXT: return "image"
    if ext in ARCHIVE_EXT: return "archive"
    if ext in AUDIO_EXT: return "audio"
    if ext in VIDEO_EXT: return "video"
    if ext == ".pdf": return "pdf"
    if ext in (".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".rtf", ".epub", ".doc", ".xls", ".eml", ".msg"):
        return ext[1:]
    if ext in (".csv", ".tsv"):
        return "text"
    if ext in TEXT_EXT or not ext:
        return "text"
    return "binary"


# ---------------- magic bytes & binary inspection ----------------
_MAGICS = [
    (b"%PDF-", "PDF document"),
    (b"PK\x03\x04", "ZIP / Office / OpenDocument archive"),
    (b"PK\x05\x06", "ZIP archive (empty)"),
    (b"7z\xbc\xaf\x27\x1c", "7-Zip archive"),
    (b"Rar!\x1a\x07\x01\x00", "RAR5 archive"),
    (b"Rar!\x1a\x07\x00", "RAR archive"),
    (b"\x1f\x8b\x08", "GZIP compressed data"),
    (b"BZh", "BZIP2 compressed data"),
    (b"\xfd7zXZ\x00", "XZ compressed data"),
    (b"\x89PNG\r\n\x1a\n", "PNG image"),
    (b"\xff\xd8\xff", "JPEG image"),
    (b"GIF87a", "GIF image"),
    (b"GIF89a", "GIF image"),
    (b"BM", "BMP image"),
    (b"II*\x00", "TIFF image (little-endian)"),
    (b"MM\x00*", "TIFF image (big-endian)"),
    (b"SQLite format 3\x00", "SQLite 3 database"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "Microsoft OLE2 Compound File (.doc/.xls/.msg)"),
    (b"MZ", "Windows PE executable / DLL (not executed)"),
    (b"\x7fELF", "Linux ELF binary (not executed)"),
    (b"\xcf\xfa\xed\xfe", "macOS Mach-O binary (not executed)"),
    (b"\x00asm", "WebAssembly binary"),
    (b"ID3", "MP3 audio"),
    (b"fLaC", "FLAC audio"),
    (b"OggS", "Ogg audio/video"),
    (b"\x1a\x45\xdf\xa3", "Matroska / WebM media"),
]


def detect_magic(head: bytes) -> str:
    if not head:
        return "Empty file"
    if len(head) >= 12 and head[:4] == b"RIFF":
        if head[8:12] == b"WEBP": return "WebP image"
        if head[8:12] == b"WAVE": return "WAV audio"
        if head[8:12] == b"AVI ": return "AVI video"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        brand = head[8:12].decode("ascii", errors="ignore").strip()
        if brand in ("heic", "heix", "hevc", "mif1", "msf1"):
            return f"HEIC/HEIF image ({brand})"
        return f"MP4/ISO media ({brand})"
    for sig, label in _MAGICS:
        if head.startswith(sig):
            return label
    if b"\x00" not in head[:4096]:
        return "Plain text / UTF-8"
    return "Unknown binary data"


def inspect_binary(path: Path) -> str:
    """Safe metadata inspection for unknown/binary files: type, size, SHA-256, hex + ASCII strings preview."""
    raw = path.read_bytes()
    size = len(raw)
    sha = hashlib.sha256(raw).hexdigest()
    magic = detect_magic(raw[:64])
    # Hex preview (first 256 bytes, 16 bytes/row)
    hex_lines = []
    sample = raw[:256]
    for off in range(0, len(sample), 16):
        chunk = sample[off:off + 16]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        hex_lines.append(f"{off:04x}: {hexs:<47}  {asc}")
    # Printable ASCII strings (length >= 5, up to 40 strings)
    strings = [m.group(0).decode("ascii", errors="ignore") for m in re.finditer(rb"[ -~]{5,120}", raw[:262144])]
    uniq_strings = []
    seen = set()
    for s in strings:
        if s not in seen:
            seen.add(s)
            uniq_strings.append(s)
        if len(uniq_strings) >= 40:
            break
    out = [
        f"Binary file inspection (read-only, never executed):",
        f"- Detected type: {magic}",
        f"- Size: {size:,} bytes",
        f"- SHA-256: {sha}",
    ]
    if hex_lines:
        out.append("\nHex preview (first 256 bytes):\n" + "\n".join(hex_lines))
    if uniq_strings:
        out.append("\nPrintable strings preview:\n" + "\n".join(uniq_strings))
    return "\n".join(out)


# ---------------- zip-slip & temp dir helpers ----------------
def _tmp_extract_dir() -> Path:
    root = data_dir() / "tmp_extract" / uuid.uuid4().hex[:12]
    root.mkdir(parents=True, exist_ok=True)
    return root


def safe_archive_member(member_name: str, dest_root: Path) -> Path:
    """Validate an archive member path against zip-slip; return resolved destination path inside dest_root."""
    raw = str(member_name or "").replace("\\", "/")
    if not raw or "\x00" in raw:
        raise ArchiveSafetyError(f"Unsafe archive entry path: {member_name!r}")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ArchiveSafetyError(f"Zip-slip blocked (absolute path): {member_name!r}")
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if not parts or any(p == ".." for p in parts):
        raise ArchiveSafetyError(f"Zip-slip blocked (path traversal): {member_name!r}")
    target = (dest_root / Path(*parts)).resolve()
    root_res = dest_root.resolve()
    if root_res not in target.parents and target != root_res:
        raise ArchiveSafetyError(f"Zip-slip blocked (escapes extraction root): {member_name!r}")
    return target


def _check_ratio(uncompressed: int, compressed: int):
    if uncompressed > MAX_ARCHIVE_UNCOMPRESSED:
        raise ArchiveSafetyError(
            f"Archive rejected (zip-bomb limit): uncompressed size exceeds {MAX_ARCHIVE_UNCOMPRESSED // (1024 * 1024)} MB."
        )
    if compressed > 0 and uncompressed > 1024 * 1024 and (uncompressed / compressed) > MAX_ARCHIVE_RATIO:
        raise ArchiveSafetyError(
            f"Archive rejected (zip-bomb limit): compression ratio {uncompressed / compressed:.0f}:1 exceeds {int(MAX_ARCHIVE_RATIO)}:1."
        )


def _copy_bounded(src_stream, dst_path: Path, remaining: int) -> int:
    """Stream bytes from src_stream to dst_path, aborting if it exceeds remaining or MAX_SINGLE_EXTRACTED."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    limit = min(remaining, MAX_SINGLE_EXTRACTED)
    written = 0
    with open(dst_path, "wb") as out:
        while True:
            buf = src_stream.read(65536)
            if not buf:
                break
            written += len(buf)
            if written > limit:
                raise ArchiveSafetyError(
                    f"Archive rejected (zip-bomb limit): extracted data exceeded safety cap."
                )
            out.write(buf)
    return written


# ---------------- XML / Office / OpenDocument / EPUB / RTF / Email ----------------
def _safe_xml_check(data: bytes):
    upper = data[:4096].upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        raise ValueError("XML with DOCTYPE/ENTITY declarations is rejected for safety.")


def _xml_text(data: bytes, para_tags: set[str]) -> str:
    _safe_xml_check(data)
    out, cur = [], []
    for _ev, el in ET.iterparse(io.BytesIO(data), events=("end",)):  # nosec B314
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "t" and el.text:
            cur.append(el.text)
        elif tag == "tab":
            cur.append("\t")
        elif tag in ("br", "cr"):
            cur.append("\n")
        elif tag in para_tags:
            out.append("".join(cur)); cur = []
        el.clear()
    if cur:
        out.append("".join(cur))
    return "\n".join(l for l in out if l.strip())


def extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        parts = ["word/document.xml"] + sorted(
            n for n in z.namelist() if re.match(r"word/(header|footer|footnotes)\d*\.xml", n)
        )
        return "\n\n".join(_xml_text(z.read(n), {"p"}) for n in parts if n in z.namelist())


def extract_pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        slides = sorted(
            (n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
            key=lambda n: int(re.findall(r"\d+", n)[-1]),
        )
        out = []
        for i, n in enumerate(slides, 1):
            t = _xml_text(z.read(n), {"p"})
            num = re.findall(r"\d+", n)[-1]
            notes = f"ppt/notesSlides/notesSlide{num}.xml"
            if notes in z.namelist():
                nt = _xml_text(z.read(notes), {"p"})
                if nt.strip():
                    t += "\n(Notes) " + nt
            out.append(f"--- Slide {i} ---\n{t}")
        return "\n\n".join(out)


def extract_xlsx(path: Path, max_rows: int = 2000) -> str:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    out = []
    for ws in wb.worksheets:
        rows = []
        total_rows = 0
        max_cols = 0
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            total_rows += 1
            if any(v is not None for v in row):
                max_cols = max(max_cols, len(row))
                if len(rows) < max_rows:
                    rows.append(",".join("" if v is None else str(v) for v in row))
        out.append(f"--- Sheet: {ws.title} ({total_rows} rows, {max_cols} cols) ---")
        out.extend(rows)
        if total_rows > max_rows:
            out.append("…(more rows not shown)")
    wb.close()
    return "\n".join(out)


def extract_odt_odp(path: Path, is_slides: bool = False) -> str:
    with zipfile.ZipFile(path) as z:
        if "content.xml" not in z.namelist():
            return ""
        data = z.read("content.xml")
    _safe_xml_check(data)
    root = ET.fromstring(data)
    if is_slides:
        out = []
        idx = 0
        for el in root.iter():
            if el.tag.rsplit("}", 1)[-1] == "page":
                idx += 1
                txt = "\n".join(t.strip() for t in el.itertext() if t and t.strip())
                out.append(f"--- Slide {idx} ---\n{txt}")
        if out:
            return "\n\n".join(out)
    lines = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("p", "h"):
            txt = "".join(el.itertext()).strip()
            if txt:
                lines.append(txt)
    return "\n".join(lines)


def extract_ods(path: Path, max_rows: int = 2000) -> str:
    with zipfile.ZipFile(path) as z:
        if "content.xml" not in z.namelist():
            return ""
        data = z.read("content.xml")
    _safe_xml_check(data)
    root = ET.fromstring(data)
    out = []
    for tbl in root.iter():
        if tbl.tag.rsplit("}", 1)[-1] != "table":
            continue
        name = next((v for k, v in tbl.attrib.items() if k.endswith("}name") or k == "name"), "Sheet")
        out.append(f"--- Sheet: {name} ---")
        r_count = 0
        for row in tbl:
            if row.tag.rsplit("}", 1)[-1] != "table-row":
                continue
            vals = []
            for cell in row:
                if cell.tag.rsplit("}", 1)[-1] not in ("table-cell", "covered-table-cell"):
                    continue
                rep = int(next((v for k, v in cell.attrib.items() if k.endswith("number-columns-repeated")), "1") or "1")
                txt = "".join(cell.itertext()).strip()
                vals.extend([txt] * min(rep, 30))
            while vals and not vals[-1]:
                vals.pop()
            if vals:
                r_count += 1
                if r_count <= max_rows:
                    out.append(",".join(vals))
        if r_count > max_rows:
            out.append("…(more rows not shown)")
    return "\n".join(out)


def extract_epub(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        ordered = []
        if "META-INF/container.xml" in names:
            try:
                cdata = z.read("META-INF/container.xml")
                _safe_xml_check(cdata)
                croot = ET.fromstring(cdata)
                opf = next((el.attrib.get("full-path") for el in croot.iter() if el.tag.endswith("rootfile")), None)
                if opf and opf in names:
                    odata = z.read(opf)
                    _safe_xml_check(odata)
                    oroot = ET.fromstring(odata)
                    base = str(Path(opf).parent)
                    base = "" if base == "." else base + "/"
                    manifest = {}
                    for el in oroot.iter():
                        if el.tag.endswith("item") and el.attrib.get("id") and el.attrib.get("href"):
                            manifest[el.attrib["id"]] = base + el.attrib["href"]
                    for el in oroot.iter():
                        if el.tag.endswith("itemref") and el.attrib.get("idref") in manifest:
                            ordered.append(manifest[el.attrib["idref"]])
            except Exception:
                ordered = []
        if not ordered:
            ordered = sorted(n for n in names if n.lower().endswith((".xhtml", ".html", ".htm")))
        chapters = []
        for i, n in enumerate(ordered[:80], 1):
            if n not in names:
                continue
            raw = z.read(n).decode("utf-8", errors="replace")
            txt = strip_html(raw)
            if txt.strip():
                chapters.append(f"--- Chapter {i} ({Path(n).name}) ---\n{txt}")
        return "\n\n".join(chapters)


def extract_rtf(path: Path) -> str:
    raw = path.read_bytes().decode("latin-1", errors="replace")
    # Remove embedded destination groups like fonttbl, colortbl, stylesheet, pict, object
    raw = re.sub(r"\{\\\*(?:[^{}]|\{[^{}]*\})*\}", "", raw)
    for grp in ("fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer"):
        raw = re.sub(rf"\{{\\{grp}\b(?:[^{{}}]|\{{[^{{}}]*\}})*\}}", "", raw)
    # Decode hex escapes \'hh
    raw = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: bytes([int(m.group(1), 16)]).decode("cp1252", errors="replace"), raw)
    # Unicode escapes \uN?
    raw = re.sub(r"\\u(-?\d+)\??", lambda m: chr(int(m.group(1)) & 0xFFFF), raw)
    raw = re.sub(r"\\(par|line)\b ?", "\n", raw)
    raw = re.sub(r"\\tab\b ?", "\t", raw)
    raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", "", raw)
    raw = raw.replace("\\{", "{").replace("\\}", "}").replace("\\\\", "\\")
    raw = raw.replace("{", "").replace("}", "")
    return re.sub(r"\n{3,}", "\n\n", raw).strip()


def strip_html(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = _html.unescape(re.sub(r"[ \t]+", " ", t))
    return re.sub(r"\n\s*\n+", "\n\n", t).strip()


def extract_eml(path: Path) -> str:
    msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    out = [
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
        f"Date: {msg.get('Date', '')}",
        f"Subject: {msg.get('Subject', '')}",
        "",
    ]
    body_plain, body_html, atts = [], [], []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get_content_disposition() or "")
            ctype = part.get_content_type()
            fname = part.get_filename()
            if fname or disp == "attachment":
                atts.append(f"{fname or 'attachment'} ({ctype})")
            elif ctype == "text/plain":
                try: body_plain.append(part.get_content())
                except Exception: pass
            elif ctype == "text/html":
                try: body_html.append(strip_html(part.get_content()))
                except Exception: pass
    else:
        try:
            c = msg.get_content()
            if msg.get_content_type() == "text/html": body_html.append(strip_html(c))
            else: body_plain.append(str(c))
        except Exception:
            pass
    out.append("\n".join(body_plain) if body_plain else "\n".join(body_html))
    if atts:
        out.append("\nAttachments: " + ", ".join(atts))
    return "\n".join(out).strip()


def extract_msg(path: Path) -> str:
    try:
        import extract_msg as _em  # type: ignore
        m = _em.Message(str(path))
        parts = [f"From: {m.sender or ''}", f"To: {m.to or ''}", f"Date: {m.date or ''}", f"Subject: {m.subject or ''}", "", m.body or ""]
        m.close()
        return "\n".join(parts).strip()
    except ModuleNotFoundError:
        return _extract_ole_strings(path, "Outlook .msg (pure-Python fallback; install extract-msg for richer metadata)")


def extract_legacy_doc(path: Path) -> str:
    return _extract_ole_strings(path, "Legacy .doc (binary Word text extraction)")


def extract_legacy_xls(path: Path) -> str:
    try:
        import xlrd  # type: ignore
        wb = xlrd.open_workbook(str(path))
        out = []
        for sh in wb.sheets():
            out.append(f"--- Sheet: {sh.name} ({sh.nrows} rows, {sh.ncols} cols) ---")
            for r in range(min(sh.nrows, 2000)):
                vals = [str(sh.cell_value(r, c)) for c in range(sh.ncols)]
                if any(v.strip() for v in vals):
                    out.append(",".join(vals))
        return "\n".join(out)
    except ModuleNotFoundError:
        return _extract_ole_strings(path, "Legacy .xls (pure-Python fallback; install xlrd for full tables)")


def _extract_ole_strings(path: Path, label: str) -> str:
    raw = path.read_bytes()
    # Extract UTF-16LE runs (common in Word .doc / Outlook .msg) and ASCII runs
    u16 = [m.group(0).decode("utf-16le", errors="ignore").strip() for m in re.finditer(rb"(?:[ -~\r\n\t]\x00){6,}", raw)]
    asc = [m.group(0).decode("ascii", errors="ignore").strip() for m in re.finditer(rb"[ -~]{8,}", raw)]
    seen, lines = set(), []
    for s in u16 + asc:
        if len(s) >= 6 and s not in seen and not s.startswith(("Root Entry", "CompObj", "SummaryInformation")):
            seen.add(s)
            lines.append(s)
        if len(lines) >= 300:
            break
    return f"[{label}]\n" + "\n".join(lines)


def extract_csv_tsv(path: Path) -> str:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    raw = path.read_text("utf-8", errors="replace")
    rows = list(csv.reader(io.StringIO(raw), delimiter=delim))
    if not rows:
        return ""
    header = rows[0]
    out = [f"[Table summary: {len(rows)} rows, {len(header)} columns; headers: {', '.join(header[:15])}]"]
    for r in rows[:2000]:
        out.append(delim.join(r))
    if len(rows) > 2000:
        out.append(f"…({len(rows) - 2000} more rows not shown)")
    return "\n".join(out)


# ---------------- Local OCR (optional: RapidOCR or Tesseract) ----------------
def ocr_status() -> dict:
    has_rapid = False
    try:
        import importlib.util
        has_rapid = importlib.util.find_spec("rapidocr_onnxruntime") is not None
    except Exception:
        pass
    has_tess = bool(shutil.which("tesseract"))
    has_pytess = False
    try:
        import importlib.util
        has_pytess = importlib.util.find_spec("pytesseract") is not None
    except Exception:
        pass
    engine = "rapidocr" if has_rapid else ("tesseract" if has_tess else "")
    return {"available": bool(engine), "engine": engine, "rapidocr": has_rapid, "tesseract": has_tess, "pytesseract": has_pytess}


def run_local_ocr_image(image_path: Path) -> str:
    """Run local OCR on an image if RapidOCR or Tesseract is installed. Returns '' if unavailable."""
    st = ocr_status()
    if not st["available"]:
        return ""
    if st["rapidocr"]:
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore
            ocr = RapidOCR()
            res, _ = ocr(str(image_path))
            if res:
                return "\n".join(item[1] for item in res if len(item) >= 2 and item[1]).strip()
        except Exception:
            pass
    if st["tesseract"]:
        try:
            r = subprocess.run(["tesseract", str(image_path), "stdout", "--psm", "3"], capture_output=True, text=True, timeout=45)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except Exception:
            pass
    return ""


def extract_pdf(path: Path, password: str | None = None) -> str:
    from pypdf import PdfReader
    r = PdfReader(str(path))
    if r.is_encrypted:
        if not password:
            raise PasswordRequiredError("This PDF is password-protected. Enter the password to unlock it.")
        try:
            ok = r.decrypt(password)
        except Exception:
            ok = 0
        if not ok:
            raise PasswordRequiredError("Incorrect password for this PDF. Please try again.")
    out = []
    empty_pages = []
    for i, pg in enumerate(r.pages, 1):
        try:
            t = pg.extract_text() or ""
        except Exception as e:
            t = f"(could not read this page: {e})"
        if not t.strip():
            empty_pages.append(i)
        out.append(f"--- Page {i} ---\n{t.strip()}")
    txt = "\n\n".join(out)
    # If scanned (no text layer), try local OCR if available
    if not re.sub(r"--- Page \d+ ---|\s", "", txt):
        st = ocr_status()
        ocr_text = ""
        if st["available"] and shutil.which("pdftoppm"):
            tmp = _tmp_extract_dir()
            try:
                subprocess.run(["pdftoppm", "-png", "-r", "150", "-f", "1", "-l", "10", str(path), str(tmp / "pg")],
                               capture_output=True, timeout=60, check=False)
                pg_out = []
                for idx, png in enumerate(sorted(tmp.glob("pg*.png")), 1):
                    ot = run_local_ocr_image(png)
                    if ot:
                        pg_out.append(f"--- Page {idx} (OCR) ---\n{ot}")
                ocr_text = "\n\n".join(pg_out)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        if ocr_text:
            txt = ocr_text
        else:
            txt += "\n\n(No text layer found - this PDF is probably scanned images; text could not be extracted. Install optional local OCR to read scanned PDFs.)"
    return txt


# ---------------- Image metadata + optional OCR ----------------
def inspect_image(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"width": None, "height": None, "format": path.suffix.lstrip(".").upper(), "exif": {}, "ocr_text": ""}
    try:
        if path.suffix.lower() in (".heic", ".heif"):
            try:
                import pillow_heif  # type: ignore
                pillow_heif.register_heif_opener()
            except Exception:
                info["note"] = "HEIC/HEIF image (install pillow-heif for full decoding)."
        from PIL import Image, ExifTags
        with Image.open(path) as im:
            info["width"], info["height"] = im.size
            info["format"] = im.format or info["format"]
            info["mode"] = im.mode
            exif = im.getexif() if hasattr(im, "getexif") else None
            if exif:
                for k, v in list(exif.items())[:12]:
                    tag = ExifTags.TAGS.get(k, str(k))
                    s = str(v).strip()
                    if s and len(s) < 120:
                        info["exif"][tag] = s
    except Exception:
        # Pure-Python PNG header fallback
        head = path.read_bytes()[:32]
        if head.startswith(b"\x89PNG\r\n\x1a\n") and len(head) >= 24:
            w, h = struct.unpack(">II", head[16:24])
            info["width"], info["height"], info["format"] = w, h, "PNG"
    ocr = run_local_ocr_image(path)
    if ocr:
        info["ocr_text"] = ocr
    return info


# ---------------- Audio & Video (v1.17 faster-whisper + ffmpeg) ----------------
def _ffprobe_info(path: Path) -> str:
    if not shutil.which("ffprobe"):
        return ""
    try:
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration,size,bit_rate:stream=codec_type,codec_name,width,height,sample_rate",
             "-of", "json", str(path)],
            capture_output=True, text=True, timeout=15,
        )
        if r.returncode != 0:
            return ""
        d = json.loads(r.stdout)
        parts = []
        dur = float((d.get("format") or {}).get("duration") or 0)
        if dur:
            parts.append(f"Duration: {dur:.1f}s")
        for s in d.get("streams") or []:
            if s.get("codec_type") == "video":
                parts.append(f"Video: {s.get('codec_name')} {s.get('width')}x{s.get('height')}")
            elif s.get("codec_type") == "audio":
                parts.append(f"Audio: {s.get('codec_name')} {s.get('sample_rate', '')}Hz")
        return " · ".join(parts)
    except Exception:
        return ""


def extract_media(path: Path, is_video: bool, upload_dir: Path | None = None) -> tuple[str, list[str]]:
    """Transcribe audio/video with v1.17 faster-whisper pipeline; for video also sample keyframes via ffmpeg."""
    notes = []
    meta_line = _ffprobe_info(path)
    if meta_line:
        notes.append(f"[Media metadata: {meta_line}]")
    frames: list[str] = []
    tmp = _tmp_extract_dir()
    try:
        wav_path: Path | None = None
        if path.suffix.lower() == ".wav" and not is_video:
            wav_path = path
        elif shutil.which("ffmpeg"):
            wav_out = tmp / "audio.wav"
            r = subprocess.run(
                ["ffmpeg", "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(wav_out)],
                capture_output=True, timeout=120,
            )
            if r.returncode == 0 and wav_out.exists() and wav_out.stat().st_size > 44:
                wav_path = wav_out
            if is_video and upload_dir is not None:
                fdir = upload_dir / "frames"
                fdir.mkdir(parents=True, exist_ok=True)
                subprocess.run(
                    ["ffmpeg", "-y", "-i", str(path), "-vf", "fps=1/5,scale='min(640,iw)':-1", "-vframes", "4", str(fdir / "frame_%02d.jpg")],
                    capture_output=True, timeout=60,
                )
                frames = [str(p.name) for p in sorted(fdir.glob("frame_*.jpg"))]
                if frames:
                    notes.append(f"[Sampled {len(frames)} video keyframes for vision analysis]")
        else:
            notes.append("(ffmpeg is not installed, so audio extraction/keyframes were skipped.)")

        transcript = ""
        if wav_path is not None:
            try:
                from . import voice as V
                st = V.voice_status()
                if st.get("stt", {}).get("ready"):
                    res = V.transcribe_audio_bytes(wav_path.read_bytes())
                    transcript = (res.get("text") or "").strip()
                else:
                    notes.append("(Offline Whisper STT is not installed yet — install it in Settings/Voice to transcribe audio & video.)")
            except Exception as e:
                notes.append(f"(Audio transcription unavailable: {e})")
        if transcript:
            notes.append("Transcript:\n" + transcript)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return "\n\n".join(notes).strip(), frames


# ---------------- Archives (zip, tar*, gz/bz2/xz, 7z, rar, nested) ----------------
def _read_inner_file(fpath: Path, rel: str, depth: int, password: str | None) -> str:
    kind = detect_kind(fpath.name)
    if kind == "archive":
        if depth >= MAX_ARCHIVE_DEPTH:
            return f"(Nested archive at max depth {MAX_ARCHIVE_DEPTH}; not expanded further)"
        txt, err, _ = extract_archive(fpath, password=password, depth=depth + 1)
        return txt if txt else f"({err or 'could not read nested archive'})"
    if kind == "image":
        info = inspect_image(fpath)
        dims = f"{info['width']}x{info['height']}" if info.get("width") else "unknown size"
        s = f"[Image: {info.get('format', 'IMG')}, {dims}]"
        if info.get("ocr_text"):
            s += "\nOCR text:\n" + info["ocr_text"]
        return s
    txt, err, _extra = extract_any(fpath, kind, password=password, depth=depth)
    if txt:
        return txt[:12000] + ("\n…(inner file truncated)" if len(txt) > 12000 else "")
    return f"({err or 'unreadable'})"


def extract_archive(path: Path, password: str | None = None, depth: int = 0) -> tuple[str, str, dict]:
    """Safely inspect, extract under data_dir()/tmp_extract, read inner files, and clean up."""
    low = path.name.lower()
    tmp = _tmp_extract_dir()
    listed: list[str] = []
    extracted_files: list[tuple[str, Path]] = []
    total_bytes = 0
    file_count = 0
    archive_size = path.stat().st_size

    try:
        # 1. ZIP
        if low.endswith(".zip"):
            with zipfile.ZipFile(path) as z:
                infos = z.infolist()
                if len(infos) > MAX_ARCHIVE_FILES:
                    raise ArchiveSafetyError(f"Archive rejected (zip-bomb limit): {len(infos)} entries exceeds max {MAX_ARCHIVE_FILES}.")
                # Check encryption first
                encrypted = any(zi.flag_bits & 0x1 for zi in infos if not zi.is_dir())
                if encrypted and not password:
                    raise PasswordRequiredError("This ZIP archive is password-protected. Enter the password to unlock it.")
                pwd_bytes = password.encode("utf-8") if password else None
                header_total = sum(zi.file_size for zi in infos if not zi.is_dir())
                _check_ratio(header_total, max(archive_size, 1))
                for zi in infos:
                    if zi.is_dir():
                        continue
                    # Reject symlinks in zip
                    if ((zi.external_attr >> 16) & 0o170000) == 0o120000:
                        raise ArchiveSafetyError(f"Unsafe symlink in archive blocked: {zi.filename!r}")
                    target = safe_archive_member(zi.filename, tmp)
                    listed.append(f"{zi.filename} ({zi.file_size:,} B)")
                    file_count += 1
                    try:
                        with z.open(zi, "r", pwd=pwd_bytes) as src:
                            n = _copy_bounded(src, target, MAX_ARCHIVE_UNCOMPRESSED - total_bytes)
                    except RuntimeError as e:
                        if "password" in str(e).lower() or "encrypted" in str(e).lower():
                            raise PasswordRequiredError("Incorrect password for this ZIP archive. Please try again.")
                        raise
                    total_bytes += n
                    _check_ratio(total_bytes, max(archive_size, 1))
                    extracted_files.append((zi.filename, target))

        # 2. TAR / TAR.GZ / TAR.BZ2 / TAR.XZ
        elif any(low.endswith(s) for s in (".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
            with tarfile.open(path, "r:*") as tf:
                members = tf.getmembers()
                if len(members) > MAX_ARCHIVE_FILES:
                    raise ArchiveSafetyError(f"Archive rejected (zip-bomb limit): {len(members)} entries exceeds max {MAX_ARCHIVE_FILES}.")
                for m in members:
                    if m.isdir():
                        continue
                    if m.issym() or m.islnk() or not m.isfile():
                        raise ArchiveSafetyError(f"Unsafe link/special entry in tar blocked: {m.name!r}")
                    target = safe_archive_member(m.name, tmp)
                    listed.append(f"{m.name} ({m.size:,} B)")
                    file_count += 1
                    src = tf.extractfile(m)
                    if src is not None:
                        with src:
                            n = _copy_bounded(src, target, MAX_ARCHIVE_UNCOMPRESSED - total_bytes)
                        total_bytes += n
                        _check_ratio(total_bytes, max(archive_size, 1))
                        extracted_files.append((m.name, target))

        # 3. Single compressed files (.gz, .bz2, .xz)
        elif low.endswith((".gz", ".bz2", ".xz")):
            inner_name = Path(path.name).stem or "decompressed.bin"
            target = safe_archive_member(inner_name, tmp)
            opener = gzip.open if low.endswith(".gz") else (bz2.open if low.endswith(".bz2") else lzma.open)
            with opener(path, "rb") as src:
                n = _copy_bounded(src, target, MAX_ARCHIVE_UNCOMPRESSED)
            _check_ratio(n, max(archive_size, 1))
            listed.append(f"{inner_name} ({n:,} B)")
            file_count = 1
            extracted_files.append((inner_name, target))

        # 4. 7Z
        elif low.endswith(".7z"):
            try:
                import py7zr  # type: ignore
                with py7zr.SevenZipFile(path, mode="r", password=password) as sz:
                    if sz.needs_password() and not password:
                        raise PasswordRequiredError("This 7z archive is password-protected. Enter the password to unlock it.")
                    names = sz.getnames()
                    if len(names) > MAX_ARCHIVE_FILES:
                        raise ArchiveSafetyError(f"Archive rejected (zip-bomb limit): {len(names)} entries exceeds max {MAX_ARCHIVE_FILES}.")
                    for nm in names:
                        safe_archive_member(nm, tmp)
                    sz.extractall(path=tmp)
                for dp, _dns, fns in os.walk(tmp):
                    for fn in fns:
                        fp = Path(dp) / fn
                        rel = fp.relative_to(tmp).as_posix()
                        szb = fp.stat().st_size
                        total_bytes += szb
                        _check_ratio(total_bytes, max(archive_size, 1))
                        listed.append(f"{rel} ({szb:,} B)")
                        extracted_files.append((rel, fp))
                file_count = len(extracted_files)
            except ModuleNotFoundError:
                seven = shutil.which("7z") or shutil.which("7za")
                if not seven:
                    return inspect_binary(path), "Reading .7z archives needs 'py7zr' or 7-Zip (7z) installed.", {}
                lr = subprocess.run([seven, "l", "-slt", str(path)], capture_output=True, text=True, timeout=30)
                if "Encrypted = +" in lr.stdout and not password:
                    raise PasswordRequiredError("This 7z archive is password-protected. Enter the password to unlock it.")
                paths_in = [m.group(1).strip() for m in re.finditer(r"^Path = (.+)$", lr.stdout, re.M)][1:]
                if len(paths_in) > MAX_ARCHIVE_FILES:
                    raise ArchiveSafetyError(f"Archive rejected (zip-bomb limit): {len(paths_in)} entries exceeds max {MAX_ARCHIVE_FILES}.")
                for nm in paths_in:
                    safe_archive_member(nm, tmp)
                cmd = [seven, "x", "-y", f"-o{tmp}", f"-p{password or ''}", str(path)]
                xr = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
                if xr.returncode != 0:
                    if "Wrong password" in (xr.stderr + xr.stdout):
                        raise PasswordRequiredError("Incorrect password for this 7z archive. Please try again.")
                    raise ValueError(f"7z extraction failed: {(xr.stderr or xr.stdout).strip()[:200]}")
                for dp, _dns, fns in os.walk(tmp):
                    for fn in fns:
                        fp = Path(dp) / fn
                        rel = fp.relative_to(tmp).as_posix()
                        szb = fp.stat().st_size
                        total_bytes += szb
                        _check_ratio(total_bytes, max(archive_size, 1))
                        listed.append(f"{rel} ({szb:,} B)")
                        extracted_files.append((rel, fp))
                file_count = len(extracted_files)

        # 5. RAR
        elif low.endswith(".rar"):
            try:
                import rarfile  # type: ignore
                with rarfile.RarFile(path) as rf:
                    infos = rf.infolist()
                    if len(infos) > MAX_ARCHIVE_FILES:
                        raise ArchiveSafetyError(f"Archive rejected (zip-bomb limit): {len(infos)} entries exceeds max {MAX_ARCHIVE_FILES}.")
                    if rf.needs_password() and not password:
                        raise PasswordRequiredError("This RAR archive is password-protected. Enter the password to unlock it.")
                    for ri in infos:
                        if ri.is_dir():
                            continue
                        target = safe_archive_member(ri.filename, tmp)
                        listed.append(f"{ri.filename} ({ri.file_size:,} B)")
                        file_count += 1
                        try:
                            with rf.open(ri, pwd=password) as src:
                                n = _copy_bounded(src, target, MAX_ARCHIVE_UNCOMPRESSED - total_bytes)
                            total_bytes += n
                            _check_ratio(total_bytes, max(archive_size, 1))
                            extracted_files.append((ri.filename, target))
                        except rarfile.RarCannotExec:
                            # unrar/bsdtar/7z backend not installed — still return the file listing + clear note!
                            listing = "Archive contents (" + str(len(listed)) + " files):\n" + "\n".join("- " + x for x in listed)
                            return listing, "RAR contents listed, but extracting inner files needs 'unrar' or 7-Zip on your system.", {"archive_files": len(listed)}
                        except (rarfile.BadRarFile, rarfile.PasswordRequired, rarfile.RarWrongPassword):
                            raise PasswordRequiredError("Incorrect or missing password for this RAR archive.")
            except ModuleNotFoundError:
                return inspect_binary(path), "Reading .rar archives needs 'rarfile' + unrar/7-Zip.", {}

        # Read inner files
        parts = [f"Archive contents ({len(listed)} file{'s' if len(listed) != 1 else ''}, {total_bytes:,} bytes uncompressed):"]
        parts.extend("- " + x for x in listed)
        parts.append("")
        chars_used = sum(len(p) for p in parts)
        for rel, fpath in extracted_files:
            if chars_used >= MAX_EXTRACTED_TEXT:
                parts.append("…(remaining inner files omitted due to text cap)")
                break
            body = _read_inner_file(fpath, rel, depth, password)
            block = f"=== File: {rel} ===\n{body}"
            parts.append(block)
            chars_used += len(block)
        return "\n".join(parts), "", {"archive_files": len(listed), "uncompressed_bytes": total_bytes}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------- Master dispatcher ----------------
def extract_any(path: Path, kind: str, password: str | None = None, depth: int = 0, upload_dir: Path | None = None) -> tuple[str, str, dict]:
    """Return (extracted_text, error_note, extra_meta)."""
    path = Path(path)
    extra: dict[str, Any] = {}
    try:
        if kind == "archive":
            return extract_archive(path, password=password, depth=depth)
        if kind == "pdf":
            return extract_pdf(path, password=password), "", extra
        if kind == "docx":
            return extract_docx(path), "", extra
        if kind == "doc":
            return extract_legacy_doc(path), "", extra
        if kind == "odt":
            return extract_odt_odp(path, is_slides=False), "", extra
        if kind == "odp":
            return extract_odt_odp(path, is_slides=True), "", extra
        if kind == "ods":
            return extract_ods(path), "", extra
        if kind == "rtf":
            return extract_rtf(path), "", extra
        if kind == "epub":
            return extract_epub(path), "", extra
        if kind == "pptx":
            return extract_pptx(path), "", extra
        if kind == "xlsx":
            return extract_xlsx(path), "", extra
        if kind == "xls":
            return extract_legacy_xls(path), "", extra
        if kind == "eml":
            return extract_eml(path), "", extra
        if kind == "msg":
            return extract_msg(path), "", extra
        if kind in ("audio", "video"):
            txt, frames = extract_media(path, is_video=(kind == "video"), upload_dir=upload_dir)
            if frames:
                extra["frames"] = frames
            return txt, "", extra
        if kind == "text":
            raw = path.read_bytes()
            if b"\x00" in raw[:4096]:
                return inspect_binary(path), "This looks like a binary file, so there is no plain text to read (binary metadata shown instead).", extra
            ext = path.suffix.lower()
            if ext in (".csv", ".tsv"):
                return extract_csv_tsv(path), "", extra
            t = raw.decode("utf-8", errors="replace")
            if ext in (".html", ".htm"):
                t = strip_html(t)
            elif ext in CODE_LANG:
                extra["language"] = CODE_LANG[ext]
            return t, "", extra
        # Unknown / binary: always return safe magic-byte, size, hash & hex/strings inspection!
        return inspect_binary(path), "Jiv can't read this binary format as plain text — showing file type, SHA-256 hash, hex and strings preview.", extra
    except PasswordRequiredError as e:
        extra["needs_password"] = True
        return "", str(e), extra
    except ArchiveSafetyError as e:
        extra["safety_blocked"] = True
        return "", str(e), extra
    except ModuleNotFoundError as e:
        return "", f"Reading {kind.upper()} files needs the Python package '{e.name}'.", extra
    except Exception as e:
        return "", f"Could not read the file: {type(e).__name__}: {e}", extra


# ---------------- Large-file chunking, summary & local retrieval ----------------
def build_chunks(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[dict]:
    if not text or len(text) <= CHUNK_THRESHOLD:
        return []
    chunks = []
    n = len(text)
    pos = 0
    idx = 0
    while pos < n:
        end = min(n, pos + chunk_size)
        if end < n:
            nl = text.rfind("\n", pos + chunk_size // 2, end)
            if nl > pos:
                end = nl + 1
        chunks.append({"index": idx, "start": pos, "end": end, "text": text[pos:end]})
        if end >= n:
            break
        pos = max(pos + 1, end - overlap)
        idx += 1
        if idx >= 500:
            break
    return chunks


def summarize_text(name: str, kind: str, text: str, extra: dict | None = None) -> str:
    if not text:
        return ""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    headings = [l for l in lines if l.startswith(("--- ", "=== ", "# ", "## ", "Archive contents", "[Table summary"))][:8]
    head_preview = " | ".join(headings) if headings else " ".join(lines[:3])[:240]
    info = f"{name} ({kind}, {len(text):,} chars, {len(lines):,} lines)"
    if extra and extra.get("archive_files"):
        info += f", {extra['archive_files']} inner files"
    if extra and extra.get("language"):
        info += f", {extra['language']}"
    return f"{info}. Highlights: {head_preview[:300]}"


_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}", re.I)


def search_chunks(chunks: list[dict], query: str, top_k: int = 3) -> list[dict]:
    """Simple offline BM25/TF-IDF local retrieval over file chunks for follow-up questions."""
    if not chunks or not query:
        return []
    q_terms = [t.lower() for t in _TOKEN_RE.findall(query)]
    if not q_terms:
        return chunks[:top_k]
    n_docs = len(chunks)
    df: Counter[str] = Counter()
    doc_tfs = []
    for ch in chunks:
        tf = Counter(t.lower() for t in _TOKEN_RE.findall(ch["text"]))
        doc_tfs.append(tf)
        for term in set(q_terms):
            if tf[term]:
                df[term] += 1
    scored = []
    for ch, tf in zip(chunks, doc_tfs):
        score = 0.0
        for term in q_terms:
            c = tf[term]
            if c:
                idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                score += idf * (c / (c + 1.2))
        if score > 0:
            scored.append((score, ch))
    scored.sort(key=lambda x: -x[0])
    return [ch for _s, ch in scored[:top_k]]
