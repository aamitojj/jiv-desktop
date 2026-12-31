"""Every icons.js key has 3D assets at 24, 48, 72 and 96 px, plus the app emblem files."""
import json, re, unittest
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SIZES = (24, 48, 72, 96)

def icon_keys():
    text = (ROOT / "jiv/static/icons.js").read_text(encoding="utf-8").split("const JIV_ICON_ALIASES")[0]
    return re.findall(r"^  ([a-z]+): '", text, re.M)

class IconAssets(unittest.TestCase):
    def test_every_icon_has_all_scales(self):
        keys = icon_keys()
        self.assertGreaterEqual(len(keys), 59)
        self.assertEqual(len(keys), len(set(keys)))
        manifest = json.loads((ROOT / "jiv/static/icons3d/manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(set(manifest["icons"]), set(keys))
        for name in keys:
            for size in SIZES:
                p = ROOT / "jiv/static/icons3d" / f"{name}-{size}.webp"
                self.assertTrue(p.is_file(), p)
                im = Image.open(p)
                self.assertEqual(im.size, (size, size), p)
                self.assertEqual(im.mode, "RGBA", p)
                alpha = im.getchannel("A")
                self.assertGreater(sum(1 for v in alpha.getdata() if v > 20), size, p)

    def test_app_emblem_exports(self):
        ico = Image.open(ROOT / "installer/jiv.ico")
        sizes = {s[0] for s in ico.ico.sizes()}
        for s in (16, 24, 32, 48, 64, 128, 256):
            self.assertIn(s, sizes)
        fav = Image.open(ROOT / "jiv/static/favicon.png")
        self.assertEqual(fav.size, (64, 64))
        emblem = Image.open(ROOT / "jiv/static/icon.png")
        self.assertEqual(emblem.size, (256, 256))
        self.assertEqual(Image.open(ROOT / "installer/header.bmp").size, (150, 57))
        self.assertEqual(Image.open(ROOT / "installer/welcome.bmp").size, (164, 314))

    def test_settings_offer_icon_style(self):
        app = (ROOT / "jiv/static/app.js").read_text(encoding="utf-8")
        self.assertIn('id="s_icons"', app)
        self.assertIn("3D (default)", app)
        self.assertIn('id="s_openin"', app)
        cfg = (ROOT / "jiv/config.py").read_text(encoding="utf-8")
        self.assertIn('"icon_style": "3d"', cfg)
        self.assertIn('"open_in": "window"', cfg)

if __name__ == "__main__":
    unittest.main()
