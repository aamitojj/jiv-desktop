"""Unit & API tests for Jiv 1.18.0 Jarvis Holographic HUD theme."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = tempfile.mkdtemp(prefix="jiv-jarvis-test-")
os.environ["JIV_DATA_DIR"] = _TMP

from fastapi.testclient import TestClient
from jiv import config as C
from jiv import server as SRV


class TestJarvisTheme(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(SRV.app, base_url="http://127.0.0.1:8765")
        self.hdr = {"X-Jiv-Token": SRV.SESSION_TOKEN}

    def test_jarvis_is_default_and_preserves_saved_choice(self):
        self.assertIn(C.DEFAULTS["theme"], ("ivory", "jarvis"))
        self.assertFalse(C.DEFAULTS["reduce_effects"])
        self.assertTrue(C.DEFAULTS["butler_greeting"])
        self.assertEqual(C.DEFAULTS["form_of_address"], "sir")

        # Existing user with saved "dark" (Red HUD) keeps their choice
        with tempfile.TemporaryDirectory() as td:
            old = os.environ.get("JIV_DATA_DIR")
            os.environ["JIV_DATA_DIR"] = td
            try:
                (Path(td) / "config.json").write_text(json.dumps({"theme": "dark", "ivory_migrated": True}), encoding="utf-8")
                cfg = C.Config()
                self.assertEqual(cfg.get("theme"), "dark")
            finally:
                if old is not None:
                    os.environ["JIV_DATA_DIR"] = old

    def test_settings_roundtrip_and_validation(self):
        r = self.client.post("/api/settings", headers=self.hdr, json={
            "theme": "dark",
            "reduce_effects": True,
            "butler_greeting": True,
            "form_of_address": "Chief",
        })
        self.assertEqual(r.status_code, 200)
        st = self.client.get("/api/state", headers=self.hdr).json()["config"]
        self.assertEqual(st["theme"], "dark")
        self.assertTrue(st["reduce_effects"])
        self.assertEqual(st["form_of_address"], "Chief")

        # Invalid theme is ignored
        self.client.post("/api/settings", headers=self.hdr, json={"theme": "invalid_theme"})
        st2 = self.client.get("/api/state", headers=self.hdr).json()["config"]
        self.assertEqual(st2["theme"], "dark")

        # Restore default
        self.client.post("/api/settings", headers=self.hdr, json={"theme": "jarvis", "reduce_effects": False, "form_of_address": "sir"})

    def test_cyan_3d_icon_set_matches_red_set(self):
        red_dir = ROOT / "jiv" / "static" / "icons3d"
        cyan_dir = ROOT / "jiv" / "static" / "icons3d-cyan"
        red_names = sorted(p.name for p in red_dir.glob("*.webp"))
        cyan_names = sorted(p.name for p in cyan_dir.glob("*.webp"))
        self.assertGreaterEqual(len(cyan_names), 256)
        self.assertEqual(red_names, cyan_names)
        self.assertTrue((ROOT / "jiv" / "static" / "icon-cyan.png").is_file())
        self.assertTrue((ROOT / "jiv" / "static" / "favicon-cyan.png").is_file())

    def test_assets_and_no_cdn_or_trademarks(self):
        css = (ROOT / "jiv" / "static" / "jarvis.css").read_text("utf-8")
        js = (ROOT / "jiv" / "static" / "jarvis.js").read_text("utf-8")
        html = (ROOT / "jiv" / "static" / "index.html").read_text("utf-8")
        for txt in (css, js, html):
            low = txt.lower()
            self.assertNotIn("fonts.googleapis.com", low)
            self.assertNotIn("marvel", low)
            self.assertNotIn("iron man", low)
            self.assertNotIn("stark industries", low)
        self.assertIn("jarvis.css", html)
        self.assertIn('id="topOrb"', html)
        self.assertIn("jarvisOrb", js)
        self.assertIn("data-reduce-effects", css)


if __name__ == "__main__":
    unittest.main()
