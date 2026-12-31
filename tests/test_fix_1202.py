"""Jiv 1.20.2: close controls resolve through icon children; Colibri stays in the UI; glow settings exist."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "jiv" / "static"

class Fix1202(unittest.TestCase):
    def test_close_delegate_uses_closest(self):
        js = (STATIC / "app.js").read_text("utf-8")
        self.assertIn('owner("[data-close]")', js)
        self.assertNotIn("if (t.dataset.close) return closeModal();", js)
        att = (STATIC / "attach.js").read_text("utf-8")
        self.assertIn('closest("[data-rmatt]")', att)

    def test_colibri_visible(self):
        app = (STATIC / "app.js").read_text("utf-8")
        html = (STATIC / "index.html").read_text("utf-8")
        self.assertIn('id="s_provider"', app)
        self.assertIn("Colibri (local engine, 127.0.0.1:8000)", app)
        self.assertIn('id="s_colibri"', app)
        self.assertIn('id="s_colibriJump"', app)
        self.assertIn("/static/colibri.js", html)
        self.assertIn("Colibri", (STATIC / "wizard.js").read_text("utf-8"))
        self.assertIn("Colibri", (STATIC / "media.js").read_text("utf-8"))
        self.assertIn('"colibri"', (ROOT / "jiv" / "config.py").read_text("utf-8"))

    def test_glow_intensity(self):
        app = (STATIC / "app.js").read_text("utf-8")
        css = (STATIC / "glow.css").read_text("utf-8")
        self.assertIn('id="s_glow"', app)
        self.assertIn("glow_intensity", app)
        self.assertIn("text-shadow: var(--text-glow)", css)
        self.assertIn("#FF1A2B", css)
        cfg = (ROOT / "jiv" / "config.py").read_text("utf-8")
        self.assertIn('"glow_intensity": "high"', cfg)

if __name__ == "__main__":
    unittest.main()
