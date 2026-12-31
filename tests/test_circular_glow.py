"""Jiv 1.20.3: unclipped circular orb blooms and plate-free small icons at every DPI."""
import json, unittest
from pathlib import Path
from PIL import Image

ROOT=Path(__file__).resolve().parent.parent
STATIC=ROOT/"jiv"/"static"

class CircularGlowTests(unittest.TestCase):
    def test_orb_and_logo_css(self):
        css=(STATIC/"glow.css").read_text("utf-8")
        fix=css[css.index("Jiv 1.20.3"):]
        self.assertEqual(css.count("{"),css.count("}"))
        for sel in ["button.jarvis-orb", "button.top-orb-btn", ".jarvis-orb::before",
                    ".top-orb-btn::before", ".jlogo3d-slot::before"]:
            self.assertIn(sel,fix)
        self.assertIn("clip-path: none;",fix)
        self.assertIn("radial-gradient(circle closest-side",fix)
        self.assertIn("filter: none;",fix)

    def test_high_dpi_small_icons_are_plate_free(self):
        names=json.loads((STATIC/"icons3d/manifest.json").read_text("utf-8"))["icons"]
        js=(STATIC/"icons.js").read_text("utf-8")
        self.assertIn('"-72-glyph.webp 72w"',js)
        for folder in ["icons3d","icons3d-ivory","icons3d-cyan"]:
            for n in names:
                with Image.open(STATIC/folder/f"{n}-72-glyph.webp") as im:
                    self.assertEqual(im.size,(72,72))
                    a=im.convert("RGBA").getchannel("A")
                    coverage=sum(a.histogram()[32:])/(72*72)
                    self.assertGreater(coverage,.03,(folder,n))
                    self.assertLess(coverage,.48,(folder,n))
        for folder in ["icons3d-sprites","icons3d-sprites-cyan"]:
            for n in names:
                with Image.open(STATIC/folder/f"{n}-glyph.webp") as im:
                    self.assertEqual(im.size,(576,48))

if __name__=="__main__":
    unittest.main()
