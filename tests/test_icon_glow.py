"""Jiv 1.20.1: visible icon glows and deep-red metallic artwork."""
import json
import re
import unittest
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "jiv" / "static"


def data(im):
    im = im.convert("RGBA")
    return list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())


class GlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.css = (STATIC / "glow.css").read_text("utf-8")
        cls.icons = json.loads((STATIC / "icons3d" / "manifest.json").read_text("utf-8"))["icons"]

    def test_glow_assets_cover_every_icon(self):
        html = (STATIC / "index.html").read_text("utf-8")
        js = (STATIC / "icons.js").read_text("utf-8")
        self.assertIn('/static/glow.css', html)
        self.assertGreater(html.index('/static/glow.css'), html.index('/static/live3d.css'))
        manifest = json.loads((STATIC / "icons3d-glow" / "manifest.json").read_text("utf-8"))
        self.assertEqual(set(manifest["icons"]), set(self.icons))
        for name in self.icons:
            for suffix in ("", "-small"):
                with Image.open(STATIC / "icons3d-glow" / f"{name}{suffix}.webp") as im:
                    self.assertEqual(im.size, (64, 64))
                    alpha = im.convert("RGBA").getchannel("A")
                    self.assertEqual(alpha.getpixel((0, 0)), 0)
                    self.assertGreater(alpha.getextrema()[1], 200)
        for cls in ("jic-glow-base", "jic-glow-flare", "jic-glow-flash", "jic-glow-ring"):
            self.assertIn(cls, js)
        self.assertIn("--glow-delay", js)
        self.assertIn('document.addEventListener("click"', js)

    def test_theme_colors_and_states(self):
        self.assertIn("--icon-glow: #ff1028", self.css)
        self.assertRegex(self.css, r'\[data-theme="jarvis"\]\s*\{\s*--icon-glow:\s*#00ddff')
        self.assertIn(":focus-visible", self.css)
        self.assertIn(".item.active", self.css)
        self.assertIn(".chip-att", self.css)
        self.assertIn(".jlogo3d-slot::before", self.css)
        self.assertIn('setHex(0x8d0c14)', (STATIC / "live3d.js").read_text("utf-8"))

    def test_animation_performance_and_reduced_motion(self):
        for name in ("jicGlowBreathe", "jicGlowFlash", "jicGlowRing", "jicLogoBreathe"):
            m = re.search(r"@keyframes\s+" + name + r"\s*\{(.*?)\n\}", self.css, re.S)
            self.assertIsNotNone(m, name)
            props = set(re.findall(r"([\w-]+)\s*:", m.group(1)))
            self.assertTrue(props <= {"opacity", "transform"}, (name, props))
        reduced = self.css.split('[data-reduce-effects="1"]')
        self.assertGreater(len(reduced), 1)
        self.assertIn('[data-reduce-effects="1"] .jic-3d > .jic-glow > .jic-glow-base', self.css)
        self.assertIn("@media (prefers-reduced-motion: reduce)", self.css)
        for tail in [self.css[self.css.index('[data-reduce-effects="1"]'):]]:
            self.assertIn("animation: none !important", tail)
            self.assertIn("opacity: .78 !important", tail)

    def test_red_artwork_is_deep_and_contrasts_with_ivory(self):
        def linear(c):
            c /= 255
            return c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4
        def lum(rgb):
            r, g, b = map(linear, rgb[:3])
            return .2126*r + .7152*g + .0722*b
        bg = lum((250, 249, 246))
        for folder in ("icons3d", "icons3d-ivory", "icons3d-sprites", "icons3d-sprites-ivory"):
            for name in self.icons:
                suffix = ".webp" if "sprites" in folder else "-48.webp"
                with Image.open(STATIC / folder / (name + suffix)) as im:
                    reds = [p for p in data(im) if p[3] > 180 and p[0] > 35 and p[0] > 1.8 * max(p[1], p[2])]
                if len(reds) < 8:
                    continue
                reds.sort(key=lambda p: p[0])
                med = reds[len(reds)//2]
                self.assertLessEqual(med[0], 190, (folder, name, med))
                self.assertGreaterEqual(med[0], 65, (folder, name, med))
                if folder == "icons3d-ivory":
                    contrast = (bg + .05) / (lum(med) + .05)
                    self.assertGreaterEqual(contrast, 4.5, (name, med, contrast))
        # Jarvis remains cyan.
        with Image.open(STATIC / "icons3d-cyan" / "gear-96.webp") as im:
            cyan = [p for p in data(im) if p[3] > 180 and p[2] - p[0] > 50]
        self.assertGreater(len(cyan), 50)


if __name__ == "__main__":
    unittest.main()
