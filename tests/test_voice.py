"""Unit and API tests for Jiv 1.17.0 local voice pipeline (mocked audio, STT, wake word, TTS)."""
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Isolate config/db for tests
_TMP = tempfile.mkdtemp(prefix="jiv-voice-test-")
os.environ["JIV_DATA_DIR"] = _TMP

from fastapi.testclient import TestClient
from jiv import voice as VO
from jiv import desktop as DK
from jiv import server as SRV


def _make_sine_wav(freq=440.0, duration_s=0.5, amp=0.4, sr=16000):
    n = int(sr * duration_s)
    samples = [int(amp * 32767 * math.sin(2 * math.pi * freq * i / sr)) for i in range(n)]
    return VO.build_wav_pcm16(samples, sr)


def _make_silence_wav(duration_s=0.5, sr=16000):
    return VO.build_wav_pcm16([0] * int(sr * duration_s), sr)


class TestVoiceCore(unittest.TestCase):
    def tearDown(self):
        VO._stt_backend_override = None
        VO._tts_backend_override = None

    def test_wav_and_vad(self):
        silent = _make_silence_wav(0.4)
        tone = _make_sine_wav(440.0, 0.4, amp=0.35)
        v_sil = VO.has_speech(silent)
        v_tone = VO.has_speech(tone)
        self.assertTrue(v_sil["wav"])
        self.assertFalse(v_sil["has_speech"])
        self.assertTrue(v_tone["has_speech"])
        self.assertGreater(v_tone["rms"], 0.1)

        # Trim silence around a tone burst
        sr = 16000
        padded = VO.build_wav_pcm16([0] * (sr // 2) + [int(0.4 * 32767 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(sr // 4)] + [0] * (sr // 2), sr)
        trimmed = VO.trim_silence(padded, pad_ms=50)
        self.assertLess(len(trimmed), len(padded))

    def test_hardware_recommendation(self):
        low = VO.recommend_stt_model(hw={"ram": {"total_gb": 4}}, gpus=[])
        self.assertEqual(low["model"], "tiny")
        self.assertEqual(low["device"], "cpu")

        laptop = VO.recommend_stt_model(hw={"ram": {"total_gb": 8}}, gpus=[{"vendor": "nvidia", "vram_gb": 4.0}])
        self.assertEqual(laptop["model"], "base")
        self.assertEqual(laptop["device"], "cuda")

        big = VO.recommend_stt_model(hw={"ram": {"total_gb": 32}}, gpus=[{"vendor": "nvidia", "vram_gb": 8.0}])
        self.assertEqual(big["model"], "small")
        self.assertEqual(big["device"], "cuda")

    def test_wake_word_matching(self):
        m1 = VO.match_wake_phrase("Hey Jiv, chrome kholo")
        self.assertTrue(m1["detected"])
        self.assertEqual(m1["remainder"], "chrome kholo")

        m2 = VO.match_wake_phrase("Hey Jeev!")
        self.assertTrue(m2["detected"])
        self.assertEqual(m2["remainder"], "")

        m3 = VO.match_wake_phrase("हे जीव डाउनलोड्स दिखाओ")
        self.assertTrue(m3["detected"])
        self.assertEqual(m3["remainder"], "डाउनलोड्स दिखाओ")

        m4 = VO.match_wake_phrase("open chrome please")
        self.assertFalse(m4["detected"])

    def test_spoken_confirmation_never_always(self):
        for yes in ("yes", "Yes!", "haan", "ji haan", "kar do", "allow", "हाँ", "ठीक है"):
            self.assertEqual(VO.classify_spoken_confirmation(yes), "allow", yes)
        for no in ("no", "nahi", "cancel", "deny", "mat karo", "नहीं"):
            self.assertEqual(VO.classify_spoken_confirmation(no), "deny", no)
        for other in ("open downloads", "always allow everything", "what is the weather"):
            self.assertIsNone(VO.classify_spoken_confirmation(other), other)

    def test_clean_text_for_speech(self):
        md = (
            "# Report\n"
            "<think>internal reasoning</think>\n"
            "Here is **bold** and a [link](https://example.com) and https://foo.bar/baz.\n"
            "```python\ndef hi():\n    return 1\n```\n"
            "| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n| 5 | 6 |\n| 7 | 8 |\n"
        )
        clean = VO.clean_text_for_speech(md)
        self.assertNotIn("internal reasoning", clean)
        self.assertNotIn("https://", clean)
        self.assertNotIn("def hi", clean)
        self.assertIn("python code block on screen", clean.lower())
        self.assertIn("table with 4 rows on screen", clean.lower())
        self.assertIn("bold", clean)
        self.assertIn("link", clean)
        self.assertEqual(VO.detect_text_language("नमस्ते, आज मौसम कैसा है?"), "hi")
        self.assertEqual(VO.detect_text_language("Hello, how are you?"), "en")

    def test_mocked_stt_and_wake(self):
        VO._stt_backend_override = lambda wav, **kw: {"text": "Hey Jiv, downloads mein kya hai", "language": "hi", "engine": "faster_whisper", "model": "base"}
        tone = _make_sine_wav(300.0, 0.4, amp=0.3)
        tr = VO.transcribe_audio(tone, cfg={"voice_language": "hinglish"})
        self.assertTrue(tr["ok"])
        self.assertEqual(tr["text"], "Hey Jiv, downloads mein kya hai")
        self.assertIsNone(tr["confirmation"])

        wk = VO.check_wake_word(tone, cfg={"voice_wake_word": True})
        self.assertTrue(wk["ok"])
        self.assertTrue(wk["detected"])
        self.assertEqual(wk["remainder"], "downloads mein kya hai")

        # Silence skips STT
        sil = _make_silence_wav(0.4)
        tr_sil = VO.transcribe_audio(sil)
        self.assertTrue(tr_sil["ok"])
        self.assertTrue(tr_sil["empty"])

    def test_mocked_tts_and_browser_fallback(self):
        fake_wav = _make_sine_wav(220.0, 0.2, amp=0.2)
        VO._tts_backend_override = lambda clean, **kw: {"audio_bytes": fake_wav, "mime": "audio/wav", "engine": "piper", "voice": "en_US-lessac-medium"}
        res = VO.synthesize_speech("**Hello** from Jiv!")
        self.assertTrue(res["ok"])
        self.assertEqual(res["engine"], "piper")
        self.assertEqual(res["audio_bytes"], fake_wav)
        self.assertEqual(res["clean_text"], "Hello from Jiv!")

        VO._tts_backend_override = None
        fb = VO.synthesize_speech("Hello **world**", engine="browser")
        self.assertTrue(fb["ok"])
        self.assertEqual(fb["fallback"], "browser")
        self.assertEqual(fb["clean_text"], "Hello world")

    def test_local_origin_rule(self):
        self.assertFalse(DK.external_url("http://127.0.0.1:8765/", "http://127.0.0.1:8765"))
        self.assertTrue(DK.external_url("https://evil.example.com/", "http://127.0.0.1:8765"))
        self.assertTrue(DK.external_url("http://127.0.0.1:8765.evil.com/", "http://127.0.0.1:8765"))


class TestVoiceAPI(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(SRV.app, base_url="http://127.0.0.1:8765")
        self.hdr = {"X-Jiv-Token": SRV.SESSION_TOKEN}

    def tearDown(self):
        VO._stt_backend_override = None
        VO._tts_backend_override = None
        SRV.cfg.update({"voice_wake_word": False, "voice_hands_free": False, "voice_speak_replies": "voice_only"})

    def test_status_and_defaults(self):
        r = self.client.get("/api/voice/status", headers=self.hdr)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertTrue(d["local_only"])
        self.assertFalse(d["settings"]["voice_wake_word"])
        self.assertEqual(d["settings"]["voice_speak_replies"], "voice_only")
        self.assertIn("recommended", d)

    def test_settings_roundtrip(self):
        r = self.client.post("/api/voice/settings", headers=self.hdr, json={
            "voice_speak_replies": "always",
            "voice_language": "hinglish",
            "voice_speed": 1.25,
            "voice_wake_word": True,
            "voice_hands_free": True,
        })
        self.assertEqual(r.status_code, 200)
        s = r.json()["settings"]
        self.assertEqual(s["voice_speak_replies"], "always")
        self.assertEqual(s["voice_language"], "hinglish")
        self.assertAlmostEqual(s["voice_speed"], 1.25)
        self.assertTrue(s["voice_wake_word"])
        self.assertTrue(s["voice_hands_free"])

    def test_transcribe_and_wake_endpoints(self):
        VO._stt_backend_override = lambda wav, **kw: {"text": "haan", "language": "hi", "engine": "faster_whisper", "model": "base"}
        tone = _make_sine_wav(400.0, 0.4, amp=0.3)
        r = self.client.post("/api/voice/transcribe?language=hinglish", headers={**self.hdr, "Content-Type": "audio/wav"}, content=tone)
        self.assertEqual(r.status_code, 200)
        d = r.json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["text"], "haan")
        self.assertEqual(d["confirmation"], "allow")

        # Wake word is OFF by default -> disabled response
        rw = self.client.post("/api/voice/wake", headers={**self.hdr, "Content-Type": "audio/wav"}, content=tone)
        self.assertEqual(rw.status_code, 200)
        self.assertFalse(rw.json()["detected"])
        self.assertTrue(rw.json().get("disabled"))

    def test_speak_and_clean_endpoints(self):
        rc = self.client.post("/api/voice/clean", headers=self.hdr, json={"text": "**Hi** `code`"})
        self.assertEqual(rc.status_code, 200)
        self.assertEqual(rc.json()["clean_text"], "Hi code")

        fake_wav = _make_sine_wav(330.0, 0.2, amp=0.2)
        VO._tts_backend_override = lambda clean, **kw: {"audio_bytes": fake_wav, "mime": "audio/wav", "engine": "piper", "voice": "en_US-lessac-medium"}
        rs = self.client.post("/api/voice/speak", headers=self.hdr, json={"text": "Hello from Jiv"})
        self.assertEqual(rs.status_code, 200)
        self.assertIn("audio/wav", rs.headers.get("content-type", ""))
        self.assertEqual(rs.content, fake_wav)

    def test_voice_install_requires_drive_choice(self):
        # Calling /api/setup/center/voice without choosing a drive must be refused (v1.15.1 rule)
        r = self.client.post("/api/setup/center/voice", headers=self.hdr, json={"items": ["whisper_base"]})
        self.assertIn(r.status_code, (400, 403, 409))
        self.assertFalse(r.json().get("ok", True))


if __name__ == "__main__":
    unittest.main()
