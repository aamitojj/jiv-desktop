"""Jiv 1.17.0 — Local offline voice engine (STT, wake word, VAD, TTS, speech cleaner).

All speech-to-text, wake-word detection, and text-to-speech run locally on the user's PC
by default. Audio never leaves the machine unless the user explicitly selects a cloud
provider in Settings.

Hard limits:
- Voice commands go through the exact same /api/chat and permission pipeline as typed text.
- Spoken confirmations ("yes" / "haan" / "no" / "nahi") are shown on screen and can only
  approve "once" or "deny" an already-visible permission card — voice NEVER bypasses approvals.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Any, Callable, Optional

from . import config as C
from . import devices as DV
from . import hardware as HW

IS_WIN = sys.platform == "win32"
NOWIN = 0x08000000 if IS_WIN else 0

# ---- Model & voice catalog (downloaded via Setup Center with approval + drive prompt) ----
VOICE_STT_MODELS = {
    "tiny": {
        "id": "whisper_tiny",
        "model": "tiny",
        "repo": "Systran/faster-whisper-tiny",
        "name": "Whisper Tiny (faster-whisper)",
        "size_gb": 0.075,
        "size_mb": 75,
        "license": "MIT",
        "languages": ["auto", "en", "hi", "hinglish"],
        "min_ram_gb": 4,
        "note": "Fastest offline speech recognition (~75 MB). Runs smoothly on any CPU.",
    },
    "base": {
        "id": "whisper_base",
        "model": "base",
        "repo": "Systran/faster-whisper-base",
        "name": "Whisper Base (faster-whisper)",
        "size_gb": 0.145,
        "size_mb": 145,
        "license": "MIT",
        "languages": ["auto", "en", "hi", "hinglish"],
        "min_ram_gb": 6,
        "note": "Recommended balance of speed & accuracy (~145 MB) for English, Hindi & Hinglish on 4 GB GPU / 8 GB RAM.",
    },
    "small": {
        "id": "whisper_small",
        "model": "small",
        "repo": "Systran/faster-whisper-small",
        "name": "Whisper Small (faster-whisper)",
        "size_gb": 0.465,
        "size_mb": 465,
        "license": "MIT",
        "languages": ["auto", "en", "hi", "hinglish"],
        "min_ram_gb": 12,
        "note": "Higher accuracy for Hindi & Hinglish (~465 MB). Best on 6+ GB GPU or 16+ GB RAM.",
    },
}

VOSK_FALLBACK = {
    "id": "vosk_en_in",
    "name": "Vosk Small Indian English (lightweight fallback)",
    "size_gb": 0.036,
    "size_mb": 36,
    "license": "Apache-2.0",
    "url": "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip",
    "dirname": "vosk-model-small-en-in-0.4",
    "note": "Ultra-light 36 MB offline CPU speech fallback if faster-whisper is not installed.",
}

VOICE_TTS_VOICES = {
    "en_US-lessac-medium": {
        "id": "piper_en",
        "voice_id": "en_US-lessac-medium",
        "name": "Piper English (Lessac, natural)",
        "language": "en",
        "size_gb": 0.063,
        "size_mb": 63,
        "license": "MIT",
        "onnx_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
        "json_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
        "note": "Clear, natural offline English neural voice (~63 MB).",
    },
    "hi_IN-pratham-medium": {
        "id": "piper_hi",
        "voice_id": "hi_IN-pratham-medium",
        "name": "Piper Hindi (Pratham, natural)",
        "language": "hi",
        "size_gb": 0.063,
        "size_mb": 63,
        "license": "MIT",
        "onnx_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx",
        "json_url": "https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/pratham/medium/hi_IN-pratham-medium.onnx.json",
        "note": "Clear offline Hindi neural voice (~63 MB).",
    },
}

HINGLISH_INITIAL_PROMPT = (
    "Jiv, Hey Jiv, open Chrome, chrome kholo, downloads mein kya hai, "
    "c drive saaf karo, settings kholo, yes, haan, nahi, allow, deny."
)

# Wake word regex covering common phonetic transcriptions of "Hey Jiv" in English & Hindi
_WAKE_RE = re.compile(
    r"^\s*(?:hey|hi|ok|okay|he|hay|हे|हाय|ओके)\s+"
    r"(?:jiv|jeev|jib|jev|jeff|gif|jive|jeeb|जीव|जिव)"
    r"(?:[\s,.:;!?\-–—]+(.*))?$",
    re.IGNORECASE | re.DOTALL,
)

# Spoken confirmation patterns (English + Hindi + Hinglish)
_CONFIRM_ALLOW = {
    "yes", "yeah", "yep", "yup", "sure", "allow", "approve", "approved",
    "confirm", "confirmed", "ok", "okay", "proceed", "go ahead", "do it",
    "haan", "han", "ha", "haa", "ji", "ji haan", "ji han", "kar do", "kardo",
    "theek hai", "thik hai", "chalo", "allow once",
    "हाँ", "हां", "जी", "जी हाँ", "जी हां", "कर दो", "ठीक है", "चलो",
}
_CONFIRM_DENY = {
    "no", "nope", "nah", "deny", "denied", "cancel", "stop", "abort",
    "reject", "dont", "don't", "do not", "never mind", "nevermind",
    "nahi", "nahin", "na", "naa", "mat karo", "mat", "ruk", "ruko", "band karo",
    "नहीं", "ना", "मत करो", "रुक", "रुको", "बंद करो",
}

MAX_AUDIO_BYTES = 25 * 1024 * 1024  # 25 MB safety cap

# Test hooks (None in production; tests may inject deterministic mock backends)
_stt_backend_override: Optional[Callable[..., dict]] = None
_tts_backend_override: Optional[Callable[..., dict]] = None


# ---- Directory layout ----
def voice_dir(install_dir: str | Path | None = None) -> Path:
    if install_dir:
        base = Path(install_dir)
    else:
        cfg = C.Config().data
        vdir = (cfg.get("voice_install_dir") or cfg.get("media_install_dir") or "").strip()
        base = Path(vdir) if vdir else (C.data_dir() / "JivAI")
    return base / "voice"


def voice_venv_python(install_dir: str | Path | None = None) -> Optional[Path]:
    vd = voice_dir(install_dir) / "venv"
    cand = vd / ("Scripts/python.exe" if IS_WIN else "bin/python")
    return cand if cand.exists() else None


def whisper_model_dir(model_name: str, install_dir: str | Path | None = None) -> Path:
    return voice_dir(install_dir) / "whisper" / model_name


def vosk_model_dir(install_dir: str | Path | None = None) -> Path:
    return voice_dir(install_dir) / "vosk" / VOSK_FALLBACK["dirname"]


def piper_voice_paths(voice_id: str, install_dir: str | Path | None = None) -> tuple[Path, Path]:
    pdir = voice_dir(install_dir) / "piper"
    return pdir / f"{voice_id}.onnx", pdir / f"{voice_id}.onnx.json"


# ---- Hardware recommendation ----
def recommend_stt_model(hw: dict | None = None, gpus: list | None = None) -> dict:
    """Pick the best faster-whisper model size & device for this machine."""
    hw = hw if hw is not None else HW.detect()
    gpus = gpus if gpus is not None else DV.list_gpus()
    ram_gb = float((hw.get("ram") or {}).get("total_gb") or 8)
    nvidia_vram = max(
        (float(g.get("vram_gb") or 0) for g in (gpus or []) if (g.get("vendor") or "").lower() == "nvidia"),
        default=0.0,
    )
    device = "cuda" if nvidia_vram >= 3.0 else "cpu"
    compute_type = "int8_float16" if device == "cuda" else "int8"

    if nvidia_vram >= 6.0 or ram_gb >= 16.0:
        model = "small"
        reason = f"Recommended for {ram_gb:.0f} GB RAM" + (f" / {nvidia_vram:.0f} GB NVIDIA GPU" if nvidia_vram else "") + " (best Hinglish accuracy)."
    elif nvidia_vram >= 4.0 or ram_gb >= 8.0:
        model = "base"
        reason = f"Recommended for {ram_gb:.0f} GB RAM" + (f" / {nvidia_vram:.0f} GB GPU" if nvidia_vram else "") + " (fast English, Hindi & Hinglish)."
    else:
        model = "tiny"
        reason = f"Recommended for {ram_gb:.0f} GB RAM (lightweight, fastest on CPU)."

    return {
        "model": model,
        "component_id": VOICE_STT_MODELS[model]["id"],
        "size_mb": VOICE_STT_MODELS[model]["size_mb"],
        "device": device,
        "compute_type": compute_type,
        "reason": reason,
    }


# ---- Pure-Python WAV & VAD helpers ----
def parse_wav_pcm16(audio_bytes: bytes) -> tuple[list[int], int, int]:
    """Decode a PCM 16-bit WAV buffer into mono int16 samples, sample_rate, channels."""
    if not audio_bytes or len(audio_bytes) < 44:
        raise ValueError("Audio payload is too short to be a valid WAV file.")
    with wave.open(io.BytesIO(audio_bytes), "rb") as wf:
        ch = wf.getnchannels()
        sw = wf.getsampwidth()
        sr = wf.getframerate()
        n = wf.getnframes()
        raw = wf.readframes(n)
    if sw != 2:
        raise ValueError(f"Unsupported WAV sample width: {sw * 8}-bit (expected 16-bit PCM).")
    total = len(raw) // 2
    samples = list(struct.unpack(f"<{total}h", raw[: total * 2]))
    if ch > 1:
        mono = []
        for i in range(0, len(samples) - ch + 1, ch):
            mono.append(sum(samples[i : i + ch]) // ch)
        samples = mono
    return samples, sr, ch


def build_wav_pcm16(samples: list[int], sample_rate: int = 16000) -> bytes:
    """Encode mono int16 samples into a standard WAV byte buffer."""
    buf = io.BytesIO()
    clamped = [max(-32768, min(32767, int(s))) for s in samples]
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))
    return buf.getvalue()


def compute_rms(samples: list[int]) -> float:
    if not samples:
        return 0.0
    sq = sum(s * s for s in samples) / len(samples)
    return math.sqrt(sq) / 32768.0


def has_speech(audio_bytes: bytes, threshold: float = 0.012, min_ms: int = 100) -> dict:
    """Simple, deterministic energy-based Voice Activity Detection on 16-bit PCM WAV."""
    try:
        samples, sr, _ = parse_wav_pcm16(audio_bytes)
    except Exception:
        # Non-WAV (e.g. webm/ogg) — let the decoder handle it
        return {"has_speech": bool(audio_bytes), "rms": 0.0, "peak": 0.0, "duration_ms": 0, "speech_ms": 0, "wav": False}

    if not samples or sr <= 0:
        return {"has_speech": False, "rms": 0.0, "peak": 0.0, "duration_ms": 0, "speech_ms": 0, "wav": True}

    frame_len = max(1, int(sr * 0.02))  # 20 ms frames
    speech_frames = 0
    for i in range(0, len(samples), frame_len):
        frame = samples[i : i + frame_len]
        if compute_rms(frame) >= threshold:
            speech_frames += 1

    duration_ms = int(round(len(samples) * 1000.0 / sr))
    speech_ms = speech_frames * 20
    rms = compute_rms(samples)
    peak = max(abs(s) for s in samples) / 32768.0
    return {
        "has_speech": speech_ms >= min_ms and rms >= (threshold * 0.35),
        "rms": round(rms, 5),
        "peak": round(peak, 5),
        "duration_ms": duration_ms,
        "speech_ms": speech_ms,
        "wav": True,
    }


def trim_silence(audio_bytes: bytes, threshold: float = 0.010, pad_ms: int = 150) -> bytes:
    """Trim leading and trailing silence from a PCM16 WAV buffer."""
    try:
        samples, sr, _ = parse_wav_pcm16(audio_bytes)
    except Exception:
        return audio_bytes
    if not samples or sr <= 0:
        return audio_bytes
    frame_len = max(1, int(sr * 0.02))
    active = []
    for idx in range(0, len(samples), frame_len):
        if compute_rms(samples[idx : idx + frame_len]) >= threshold:
            active.append(idx)
    if not active:
        return audio_bytes
    pad = int(sr * pad_ms / 1000)
    start = max(0, active[0] - pad)
    end = min(len(samples), active[-1] + frame_len + pad)
    return build_wav_pcm16(samples[start:end], sr)


# ---- Wake word & spoken confirmation helpers ----
def match_wake_phrase(text: str) -> dict:
    """Check if transcribed text begins with the 'Hey Jiv' wake phrase."""
    t = (text or "").strip()
    if not t:
        return {"detected": False, "phrase": "", "remainder": ""}
    m = _WAKE_RE.match(t)
    if not m:
        return {"detected": False, "phrase": "", "remainder": t}
    rem = (m.group(1) or "").strip()
    phrase = t[: len(t) - len(rem)].strip(" ,.:;!?-–—") if rem else t
    return {"detected": True, "phrase": phrase, "remainder": rem}


def classify_spoken_confirmation(text: str) -> Optional[str]:
    """Classify a short spoken reply as 'allow' (once only) or 'deny', or None.

    Voice confirmation can NEVER return 'always' and never bypasses an approval card.
    """
    raw = (text or "").strip().lower()
    if not raw:
        return None
    # Strip punctuation while keeping Devanagari & apostrophes
    cleaned = re.sub(r"[^\w\s'\u0900-\u097f]", " ", raw)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return None
    if cleaned in _CONFIRM_ALLOW:
        return "allow"
    if cleaned in _CONFIRM_DENY:
        return "deny"
    # Check short 1-3 word phrases
    words = cleaned.split()
    if len(words) <= 3:
        if words[0] in ("yes", "yeah", "yep", "haan", "han", "हाँ", "हां") and not any(w in _CONFIRM_DENY for w in words):
            return "allow"
        if words[0] in ("no", "nope", "nahi", "nahin", "cancel", "deny", "नहीं"):
            return "deny"
    return None


# ---- Speech text cleaner (strips markdown, summarizes code blocks & long tables) ----
_CODE_FENCE_RE = re.compile(r"```([a-zA-Z0-9_+#.-]*)\n(.*?)```", re.DOTALL)
_TABLE_BLOCK_RE = re.compile(
    r"(?:^|\n)(\|[^\n]+\|\s*\n\|[\s:|\-]+\|\s*\n(?:\|[^\n]+\|\s*(?:\n|$))+)",
    re.MULTILINE,
)
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def detect_text_language(text: str) -> str:
    """Return 'hi' if text is predominantly Devanagari, otherwise 'en'."""
    if not text:
        return "en"
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return "en"
    deva = len(_DEVANAGARI_RE.findall(text))
    return "hi" if (deva / len(letters)) >= 0.15 else "en"


def clean_text_for_speech(text: str, max_chars: int = 2400) -> str:
    """Prepare an assistant reply for natural speech output.

    - Replaces fenced code blocks with a brief spoken note.
    - Summarizes long markdown tables (>3 data rows) instead of reading cells aloud.
    - Strips markdown syntax, URLs, HTML tags, and decorative symbols.
    """
    if not text:
        return ""
    s = str(text).replace("\r\n", "\n")

    # 1. Strip <think>...</think> reasoning blocks if any leaked
    s = re.sub(r"<think>.*?</think>", " ", s, flags=re.DOTALL | re.IGNORECASE)

    # 2. Replace fenced code blocks with a short spoken summary
    def _code_sub(m):
        lang = (m.group(1) or "").strip()
        if lang and lang.lower() not in ("text", "txt", "plain"):
            return f" I've included a {lang} code block on screen. "
        return " I've included a code block on screen. "

    s = _CODE_FENCE_RE.sub(_code_sub, s)

    # 3. Summarize long markdown tables (>3 data rows)
    def _table_sub(m):
        block = m.group(1).strip()
        lines = [ln for ln in block.splitlines() if ln.strip().startswith("|")]
        data_rows = max(0, len(lines) - 2)
        if data_rows > 3:
            return f"\nThere is a table with {data_rows} rows on screen.\n"
        # Short table: flatten cells cleanly
        out_rows = []
        for idx, ln in enumerate(lines):
            if idx == 1:
                continue  # separator row
            cells = [c.strip() for c in ln.strip("|").split("|") if c.strip()]
            if cells:
                out_rows.append(", ".join(cells))
        return "\n" + ". ".join(out_rows) + ".\n"

    s = _TABLE_BLOCK_RE.sub(_table_sub, s)

    # 4. Markdown links & images
    s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)

    # 5. Bare URLs
    s = re.sub(r"https?://\S+", "", s)

    # 6. Inline code backticks (keep the word, drop backticks)
    s = re.sub(r"`([^`]+)`", r"\1", s)

    # 7. Headings, blockquotes, horizontal rules, list markers
    s = re.sub(r"^\s{0,3}#{1,6}\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*>\s?", "", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*[-*_]{3,}\s*$", " ", s, flags=re.MULTILINE)
    s = re.sub(r"^\s*[-*+•]\s+", "", s, flags=re.MULTILINE)

    # 8. Bold / italic / strikethrough
    s = re.sub(r"(\*\*|__)(.*?)\1", r"\2", s)
    s = re.sub(r"(?<!\w)(\*|_)(.*?)\1(?!\w)", r"\2", s)
    s = re.sub(r"~~(.*?)~~", r"\1", s)

    # 9. HTML tags
    s = re.sub(r"<[^>]+>", " ", s)

    # 10. Collapse whitespace & newlines into natural sentence pauses
    s = re.sub(r"\n{2,}", ". ", s)
    s = re.sub(r"\n", ", ", s)
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"([.!?])\s*[.,]+", r"\1", s)
    s = s.strip(" ,")

    if max_chars and len(s) > max_chars:
        cut = s[:max_chars].rsplit(" ", 1)[0].rstrip(" ,;:")
        s = cut + ". See the rest on screen."
    return s


# ---- Status inspection ----
def _python_has_module(py: Path | str, mod: str) -> bool:
    try:
        r = subprocess.run(
            [str(py), "-c", f"import importlib.util, sys; sys.exit(0 if importlib.util.find_spec({mod!r}) else 1)"],
            capture_output=True, timeout=10, creationflags=NOWIN,
        )
        return r.returncode == 0
    except Exception:
        return False


def _active_python(install_dir: str | Path | None = None) -> str:
    vp = voice_venv_python(install_dir)
    return str(vp) if vp else sys.executable


def is_whisper_engine_installed(install_dir: str | Path | None = None) -> bool:
    vd = voice_dir(install_dir)
    if (vd / "whisper_engine.json").exists():
        return True
    vp = voice_venv_python(install_dir)
    if vp and _python_has_module(vp, "faster_whisper"):
        return True
    try:
        import importlib.util
        return importlib.util.find_spec("faster_whisper") is not None
    except Exception:
        return False


def is_whisper_model_installed(model_name: str, install_dir: str | Path | None = None) -> bool:
    d = whisper_model_dir(model_name, install_dir)
    if not d.exists():
        return False
    # faster-whisper CTranslate2 model has model.bin
    return (d / "model.bin").exists() or any(d.rglob("model.bin"))


def is_vosk_installed(install_dir: str | Path | None = None) -> bool:
    d = vosk_model_dir(install_dir)
    return d.exists() and any(d.iterdir())


def is_piper_voice_installed(voice_id: str, install_dir: str | Path | None = None) -> bool:
    onnx, js = piper_voice_paths(voice_id, install_dir)
    return onnx.exists() and onnx.stat().st_size > 1024 and js.exists()


def piper_executable(install_dir: str | Path | None = None) -> Optional[str]:
    vd = voice_dir(install_dir)
    vp = voice_venv_python(install_dir)
    if vp:
        cand = vp.parent / ("piper.exe" if IS_WIN else "piper")
        if cand.exists():
            return str(cand)
    p = shutil.which("piper")
    if p:
        return p
    local_bin = vd / "piper" / ("piper.exe" if IS_WIN else "piper")
    if local_bin.exists():
        return str(local_bin)
    return None


def sapi_available() -> bool:
    if IS_WIN:
        return True  # Windows always has System.Speech / SAPI built in
    try:
        import importlib.util
        if importlib.util.find_spec("pyttsx3") is not None:
            return True
    except Exception:
        pass
    return bool(shutil.which("espeak-ng") or shutil.which("espeak") or shutil.which("say"))


def voice_status(install_dir: str | Path | None = None, cfg: dict | None = None, hw: dict | None = None, gpus: list | None = None) -> dict:
    """Return full voice capability status, installed models, and hardware recommendation."""
    cfg = cfg if cfg is not None else C.Config().data
    idir = install_dir or cfg.get("voice_install_dir") or cfg.get("media_install_dir") or ""
    rec = recommend_stt_model(hw=hw, gpus=gpus)

    stt_models = []
    for key, info in VOICE_STT_MODELS.items():
        stt_models.append({
            **info,
            "installed": is_whisper_model_installed(key, idir),
            "recommended": key == rec["model"],
        })

    tts_voices = []
    for vid, info in VOICE_TTS_VOICES.items():
        tts_voices.append({
            **info,
            "installed": is_piper_voice_installed(vid, idir),
        })

    whisper_ready = is_whisper_engine_installed(idir)
    vosk_ready = is_vosk_installed(idir)
    piper_bin = piper_executable(idir)
    installed_whisper = [m["model"] for m in stt_models if m["installed"]]
    installed_piper = [v["voice_id"] for v in tts_voices if v["installed"]]

    return {
        "ok": True,
        "local_only": True,
        "voice_dir": str(voice_dir(idir)),
        "recommended": rec,
        "stt": {
            "whisper_engine": whisper_ready,
            "installed_models": installed_whisper,
            "vosk_installed": vosk_ready,
            "ready": (whisper_ready and bool(installed_whisper)) or vosk_ready,
            "models": stt_models,
            "vosk": {**VOSK_FALLBACK, "installed": vosk_ready},
        },
        "tts": {
            "piper_installed": bool(piper_bin),
            "installed_voices": installed_piper,
            "sapi_available": sapi_available(),
            "browser_fallback": True,
            "ready": bool(piper_bin and installed_piper) or sapi_available(),
            "voices": tts_voices,
        },
        "settings": {
            "voice_enabled": cfg.get("voice_enabled", True),
            "voice_speak_replies": cfg.get("voice_speak_replies", "voice_only"),
            "voice_stt_engine": cfg.get("voice_stt_engine", "auto"),
            "voice_stt_model": cfg.get("voice_stt_model", "auto"),
            "voice_language": cfg.get("voice_language", "auto"),
            "voice_tts_engine": cfg.get("voice_tts_engine", "auto"),
            "voice_tts_voice": cfg.get("voice_tts_voice", "auto"),
            "voice_speed": float(cfg.get("voice_speed", 1.0)),
            "voice_input_device": cfg.get("voice_input_device", "default"),
            "voice_wake_word": bool(cfg.get("voice_wake_word", False)),
            "voice_hands_free": bool(cfg.get("voice_hands_free", False)),
            "voice_vad_silence_ms": int(cfg.get("voice_vad_silence_ms", 1300)),
        },
    }


# ---- Speech-to-Text execution ----
def _pick_installed_whisper(preferred: str, install_dir: str | Path | None = None) -> Optional[str]:
    if preferred and preferred != "auto" and is_whisper_model_installed(preferred, install_dir):
        return preferred
    for cand in ("base", "small", "tiny"):
        if is_whisper_model_installed(cand, install_dir):
            return cand
    return None


def _run_faster_whisper(wav_path: Path, model_dir: Path, language: str, device: str, compute_type: str, install_dir: str | Path | None = None) -> dict:
    """Run faster-whisper in the voice Python environment (keeps main process memory lean)."""
    py = _active_python(install_dir)
    lang_arg = None if language in ("auto", "hinglish", "") else language
    initial_prompt = HINGLISH_INITIAL_PROMPT if language in ("auto", "hinglish", "hi", "") else None

    script = (
        "import json, sys; "
        "from faster_whisper import WhisperModel; "
        "cfg = json.loads(sys.argv[1]); "
        "m = WhisperModel(cfg['model_dir'], device=cfg['device'], compute_type=cfg['compute_type'], local_files_only=True); "
        "segs, info = m.transcribe(cfg['wav'], language=cfg['lang'], initial_prompt=cfg['prompt'], vad_filter=True, beam_size=3); "
        "text = ' '.join(s.text.strip() for s in segs if s.text.strip()).strip(); "
        "print(json.dumps({'text': text, 'language': getattr(info, 'language', '') or ''}))"
    )
    payload = json.dumps({
        "model_dir": str(model_dir),
        "wav": str(wav_path),
        "device": device,
        "compute_type": compute_type,
        "lang": lang_arg,
        "prompt": initial_prompt,
    })
    r = subprocess.run([py, "-c", script, payload], capture_output=True, text=True, timeout=120, creationflags=NOWIN)
    if r.returncode != 0:
        # Retry once on CPU if CUDA init failed
        if device == "cuda":
            payload_cpu = json.dumps({**json.loads(payload), "device": "cpu", "compute_type": "int8"})
            r = subprocess.run([py, "-c", script, payload_cpu], capture_output=True, text=True, timeout=120, creationflags=NOWIN)
        if r.returncode != 0:
            raise RuntimeError(f"faster-whisper failed: {(r.stderr or r.stdout)[-400:]}")
    out = json.loads(r.stdout.strip().splitlines()[-1])
    return {"text": out.get("text", ""), "language": out.get("language", language), "engine": "faster_whisper"}


def _run_vosk(wav_path: Path, model_dir: Path, install_dir: str | Path | None = None) -> dict:
    py = _active_python(install_dir)
    script = (
        "import json, sys, wave; from vosk import Model, KaldiRecognizer; "
        "wf = wave.open(sys.argv[1], 'rb'); "
        "rec = KaldiRecognizer(Model(sys.argv[2]), wf.getframerate()); "
        "parts = []; "
        "while True: "
        "  d = wf.readframes(4000); "
        "  if not d: break; "
        "  if rec.AcceptWaveform(d): parts.append(json.loads(rec.Result()).get('text','')); "
        "parts.append(json.loads(rec.FinalResult()).get('text','')); "
        "print(json.dumps({'text': ' '.join(p for p in parts if p).strip()}))"
    )
    r = subprocess.run([py, "-c", script, str(wav_path), str(model_dir)], capture_output=True, text=True, timeout=90, creationflags=NOWIN)
    if r.returncode != 0:
        raise RuntimeError(f"vosk failed: {(r.stderr or r.stdout)[-400:]}")
    out = json.loads(r.stdout.strip().splitlines()[-1])
    return {"text": out.get("text", ""), "language": "en", "engine": "vosk"}


def transcribe_audio(
    audio_bytes: bytes,
    cfg: dict | None = None,
    language: str | None = None,
    model: str | None = None,
    install_dir: str | Path | None = None,
) -> dict:
    """Transcribe local audio bytes to text using faster-whisper (or vosk fallback).

    Runs VAD first so silent clips return quickly without wasting CPU/GPU.
    """
    if not audio_bytes:
        return {"ok": False, "error": "No audio received.", "text": ""}
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        return {"ok": False, "error": "Audio clip is too large (max 25 MB).", "text": ""}

    cfg = cfg if cfg is not None else C.Config().data
    idir = install_dir or cfg.get("voice_install_dir") or cfg.get("media_install_dir") or ""
    lang = (language or cfg.get("voice_language") or "auto").strip().lower()
    pref_model = (model or cfg.get("voice_stt_model") or "auto").strip().lower()
    pref_engine = (cfg.get("voice_stt_engine") or "auto").strip().lower()

    vad = has_speech(audio_bytes)
    if vad["wav"] and not vad["has_speech"]:
        return {
            "ok": True,
            "empty": True,
            "text": "",
            "language": lang,
            "duration_ms": vad["duration_ms"],
            "engine": "vad",
            "model": pref_model,
            "confirmation": None,
        }

    trimmed = trim_silence(audio_bytes) if vad["wav"] else audio_bytes
    t0 = time.monotonic()

    if _stt_backend_override is not None:
        res = _stt_backend_override(trimmed, language=lang, model=pref_model, engine=pref_engine)
        text = (res.get("text") or "").strip()
        return {
            "ok": True,
            "empty": not bool(text),
            "text": text,
            "language": res.get("language") or lang,
            "duration_ms": vad["duration_ms"],
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
            "engine": res.get("engine") or "mock",
            "model": res.get("model") or pref_model,
            "confirmation": classify_spoken_confirmation(text),
        }

    # Resolve real local STT engine
    chosen_whisper = _pick_installed_whisper(pref_model, idir) if pref_engine in ("auto", "faster_whisper") else None
    use_vosk = (pref_engine == "vosk" or not chosen_whisper) and is_vosk_installed(idir)

    if not chosen_whisper and not use_vosk:
        rec = recommend_stt_model()
        return {
            "ok": False,
            "needs_install": True,
            "recommended_component": rec["component_id"],
            "error": (
                f"No offline speech model is installed yet. Open Settings → Voice (or Setup Center) "
                f"to install Whisper {rec['model'].title()} (~{rec['size_mb']} MB)."
            ),
            "text": "",
        }

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        tf.write(trimmed)
        wav_path = Path(tf.name)
    try:
        if chosen_whisper:
            rec = recommend_stt_model()
            res = _run_faster_whisper(
                wav_path,
                whisper_model_dir(chosen_whisper, idir),
                language=lang,
                device=rec["device"],
                compute_type=rec["compute_type"],
                install_dir=idir,
            )
            used_model = chosen_whisper
        else:
            res = _run_vosk(wav_path, vosk_model_dir(idir), install_dir=idir)
            used_model = "vosk-en-in"
    finally:
        wav_path.unlink(missing_ok=True)

    text = (res.get("text") or "").strip()
    return {
        "ok": True,
        "empty": not bool(text),
        "text": text,
        "language": res.get("language") or lang,
        "duration_ms": vad["duration_ms"],
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
        "engine": res.get("engine") or "faster_whisper",
        "model": used_model,
        "confirmation": classify_spoken_confirmation(text),
    }


# ---- Wake word check ----
def check_wake_word(audio_bytes: bytes, cfg: dict | None = None, install_dir: str | Path | None = None) -> dict:
    """Run local VAD + wake-word check on a short rolling audio clip.

    Only runs when voice_wake_word is explicitly enabled by the user.
    """
    cfg = cfg if cfg is not None else C.Config().data
    if not audio_bytes:
        return {"ok": True, "detected": False, "phrase": "", "remainder": "", "engine": "vad"}
    vad = has_speech(audio_bytes, threshold=0.015, min_ms=120)
    if vad["wav"] and not vad["has_speech"]:
        return {"ok": True, "detected": False, "phrase": "", "remainder": "", "engine": "vad"}

    # Transcribe with fastest installed model (tiny preferred for wake checks)
    idir = install_dir or cfg.get("voice_install_dir") or cfg.get("media_install_dir") or ""
    wake_model = "tiny" if is_whisper_model_installed("tiny", idir) else None
    tr = transcribe_audio(audio_bytes, cfg=cfg, language="hinglish", model=wake_model, install_dir=idir)
    if not tr.get("ok"):
        return {
            "ok": False,
            "detected": False,
            "error": tr.get("error", "Wake-word check unavailable."),
            "needs_install": tr.get("needs_install", False),
        }
    m = match_wake_phrase(tr.get("text", ""))
    return {
        "ok": True,
        "detected": m["detected"],
        "phrase": m["phrase"],
        "remainder": m["remainder"],
        "transcript": tr.get("text", ""),
        "engine": tr.get("engine", "faster_whisper"),
    }


# ---- Text-to-Speech execution ----
def _pick_piper_voice(text: str, preferred_voice: str, language: str, install_dir: str | Path | None = None) -> Optional[str]:
    if preferred_voice and preferred_voice != "auto" and is_piper_voice_installed(preferred_voice, install_dir):
        return preferred_voice
    lang = language if language in ("en", "hi") else detect_text_language(text)
    if lang == "hi" and is_piper_voice_installed("hi_IN-pratham-medium", install_dir):
        return "hi_IN-pratham-medium"
    if is_piper_voice_installed("en_US-lessac-medium", install_dir):
        return "en_US-lessac-medium"
    for vid in VOICE_TTS_VOICES:
        if is_piper_voice_installed(vid, install_dir):
            return vid
    return None


def _run_piper(text: str, voice_id: str, speed: float, install_dir: str | Path | None = None) -> bytes:
    exe = piper_executable(install_dir)
    if not exe:
        raise RuntimeError("Piper executable not found.")
    onnx, cfg_json = piper_voice_paths(voice_id, install_dir)
    length_scale = round(max(0.5, min(2.0, 1.0 / max(0.5, float(speed or 1.0)))), 3)
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        r = subprocess.run(
            [exe, "--model", str(onnx), "--config", str(cfg_json), "--length_scale", str(length_scale), "--output_file", str(out_path)],
            input=text.encode("utf-8"),
            capture_output=True,
            timeout=60,
            creationflags=NOWIN,
        )
        if r.returncode != 0 or not out_path.exists() or out_path.stat().st_size < 44:
            raise RuntimeError(f"Piper synthesis failed: {r.stderr.decode('utf-8', 'replace')[-300:]}")
        return out_path.read_bytes()
    finally:
        out_path.unlink(missing_ok=True)


def _run_sapi(text: str, speed: float = 1.0, voice: str = "") -> bytes:
    """Zero-download offline TTS fallback: Windows SAPI (System.Speech) or espeak-ng/pyttsx3."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
        out_path = Path(tf.name)
    try:
        if IS_WIN:
            # Built-in Windows .NET System.Speech — zero pip installs required
            rate = max(-10, min(10, int(round((float(speed or 1.0) - 1.0) * 6))))
            ps = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Rate = {rate}; "
                "$v = $env:JIV_TTS_VOICE; "
                "if ($v -and $v -ne 'auto') { try { $s.SelectVoice($v) } catch {} }; "
                "$s.SetOutputToWaveFile($env:JIV_TTS_OUT); "
                "$s.Speak($env:JIV_TTS_TEXT); "
                "$s.Dispose()"
            )
            env = {**os.environ, "JIV_TTS_OUT": str(out_path), "JIV_TTS_TEXT": text, "JIV_TTS_VOICE": voice or ""}
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, capture_output=True, timeout=45, creationflags=NOWIN)
            if r.returncode == 0 and out_path.exists() and out_path.stat().st_size >= 44:
                return out_path.read_bytes()
        elif shutil.which("espeak-ng") or shutil.which("espeak"):
            exe = shutil.which("espeak-ng") or shutil.which("espeak")
            wpm = max(90, min(320, int(round(165 * float(speed or 1.0)))))
            r = subprocess.run([exe, "-s", str(wpm), "-w", str(out_path), text], capture_output=True, timeout=30)
            if r.returncode == 0 and out_path.exists() and out_path.stat().st_size >= 44:
                return out_path.read_bytes()
        raise RuntimeError("No local system SAPI voice backend available.")
    finally:
        out_path.unlink(missing_ok=True)


def synthesize_speech(
    text: str,
    cfg: dict | None = None,
    voice: str | None = None,
    speed: float | None = None,
    language: str | None = None,
    engine: str | None = None,
    install_dir: str | Path | None = None,
) -> dict:
    """Clean markdown/code/tables and synthesize offline speech audio (WAV bytes or browser fallback)."""
    cfg = cfg if cfg is not None else C.Config().data
    idir = install_dir or cfg.get("voice_install_dir") or cfg.get("media_install_dir") or ""
    clean = clean_text_for_speech(text)
    if not clean:
        return {"ok": True, "empty": True, "clean_text": "", "audio_bytes": b"", "engine": "none"}

    spd = float(speed if speed is not None else cfg.get("voice_speed", 1.0))
    spd = max(0.6, min(1.8, spd))
    pref_voice = (voice or cfg.get("voice_tts_voice") or "auto").strip()
    pref_engine = (engine or cfg.get("voice_tts_engine") or "auto").strip().lower()
    lang = (language or cfg.get("voice_language") or "auto").strip().lower()
    detected_lang = detect_text_language(clean) if lang in ("auto", "hinglish", "") else lang

    if _tts_backend_override is not None:
        res = _tts_backend_override(clean, voice=pref_voice, speed=spd, language=detected_lang, engine=pref_engine)
        return {
            "ok": True,
            "clean_text": clean,
            "language": detected_lang,
            "speed": spd,
            **res,
        }

    if pref_engine == "browser":
        return {"ok": True, "fallback": "browser", "clean_text": clean, "language": detected_lang, "voice": pref_voice, "speed": spd, "engine": "browser"}

    # 1. Try Piper if installed and allowed
    if pref_engine in ("auto", "piper") and piper_executable(idir):
        pvoice = _pick_piper_voice(clean, pref_voice, detected_lang, idir)
        if pvoice:
            try:
                wav = _run_piper(clean, pvoice, spd, idir)
                return {"ok": True, "audio_bytes": wav, "mime": "audio/wav", "clean_text": clean, "language": detected_lang, "voice": pvoice, "speed": spd, "engine": "piper"}
            except Exception:
                if pref_engine == "piper":
                    pass  # fall through to SAPI / browser cleanly

    # 2. Try Windows SAPI / local system speech (zero-download fallback)
    if pref_engine in ("auto", "sapi", "piper") and sapi_available():
        try:
            wav = _run_sapi(clean, speed=spd, voice=pref_voice)
            return {"ok": True, "audio_bytes": wav, "mime": "audio/wav", "clean_text": clean, "language": detected_lang, "voice": pref_voice, "speed": spd, "engine": "sapi"}
        except Exception:
            pass

    # 3. Extra fallback: browser window.speechSynthesis
    return {
        "ok": True,
        "fallback": "browser",
        "clean_text": clean,
        "language": detected_lang,
        "voice": pref_voice,
        "speed": spd,
        "engine": "browser",
    }
