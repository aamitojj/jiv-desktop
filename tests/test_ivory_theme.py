"""Tests for Jiv v1.19.0 Ivory soft theme, one-time migration, red 3D icons, and light Windows titlebar."""
import json, os, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class IvoryThemeTests(unittest.TestCase):
    def test_defaults_and_fresh_install(self):
        with tempfile.TemporaryDirectory() as td:
            os.environ["JIV_DATA_DIR"] = td
            from jiv.config import Config, DEFAULTS
            self.assertEqual(DEFAULTS["theme"], "ivory")
            cfg = Config()
            self.assertEqual(cfg.get("theme"), "ivory")
            self.assertTrue(cfg.get("ivory_migrated"))
            self.assertFalse(cfg.get("ivory_notice_pending"))

    def test_existing_user_migrates_once_with_notice(self):
        with tempfile.TemporaryDirectory() as td:
            os.environ["JIV_DATA_DIR"] = td
            p = Path(td) / "config.json"
            p.write_text(json.dumps({"theme": "jarvis", "model": "qwen2.5:3b"}), "utf-8")
            from jiv.config import Config
            cfg = Config()
            self.assertEqual(cfg.get("theme"), "ivory")
            self.assertTrue(cfg.get("ivory_migrated"))
            self.assertTrue(cfg.get("ivory_notice_pending"))
            # User switches back to jarvis -> stays jarvis on next load (one-time migration!)
            cfg.update({"theme": "jarvis", "ivory_notice_pending": False})
            cfg2 = Config()
            self.assertEqual(cfg2.get("theme"), "jarvis")
            self.assertFalse(cfg2.get("ivory_notice_pending"))

    def test_static_assets_and_fonts_bundled(self):
        fonts = ROOT / "jiv/static/fonts"
        for w in ("400", "500", "600", "700"):
            self.assertTrue((fonts / f"inter-{w}.woff2").exists(), f"missing inter-{w}.woff2")
        self.assertIn("Inter", (fonts / "OFL-NOTICE.txt").read_text("utf-8"))
        self.assertTrue((ROOT / "jiv/static/ivory.css").exists())
        css = (ROOT / "jiv/static/ivory.css").read_text("utf-8")
        self.assertIn("#FAF9F6", css)
        self.assertIn('[data-theme="ivory"]', css)
        self.assertIn("data-reduce-effects", css)
        self.assertTrue((ROOT / "jiv/static/icon-ivory.png").exists())
        self.assertTrue((ROOT / "jiv/static/favicon-ivory.png").exists())
        icons = list((ROOT / "jiv/static/icons3d-ivory").glob("*.webp"))
        self.assertGreaterEqual(len(icons), 250)

    def test_index_and_js_wire_ivory(self):
        html = (ROOT / "jiv/static/index.html").read_text("utf-8")
        self.assertIn('data-theme="ivory"', html)
        self.assertIn('/static/ivory.css', html)
        self.assertIn('id="ivoryNotice"', html)
        js = (ROOT / "jiv/static/app.js").read_text("utf-8")
        self.assertIn('Ivory (default)', js)
        self.assertIn('New look: Ivory', js)
        srv = (ROOT / "jiv/server.py").read_text("utf-8")
        self.assertIn('("ivory", "jarvis", "dark", "light")', srv)
        desk = (ROOT / "jiv/desktop.py").read_text("utf-8")
        self.assertIn('if th in ("ivory", "light"):', desk)


if __name__ == "__main__":
    unittest.main()
