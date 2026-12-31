"""Jiv 1.20.3: high-resolution, plate-free artwork for small icons on high-DPI screens."""
from pathlib import Path
import sys
import ast
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from deep_red_glow import deepen, glow_mask
from tint_icons_cyan import tint_image_cyan

# Load the existing alpha-preserving ivory conversion without running its main block.
from tint_icons_ivory import tint_image_ivory

def main():
    out = ROOT / "jiv" / "static"
    names = sorted(p.name[:-len("-small.png")] for p in (ROOT/"assets/icons3d/renders").glob("*-small.png"))
    for folder, tint in (("icons3d",None),("icons3d-ivory",tint_image_ivory),("icons3d-cyan",tint_image_cyan)):
        dst=out/folder
        for n in names:
            with Image.open(ROOT/"assets/icons3d/renders"/f"{n}-small.png") as src:
                raw=src.convert("RGBA")
            if tint is tint_image_cyan:
                im=tint(raw)
                # Original cyan artwork was not deepened.
            else:
                if tint: raw=tint(raw)
                im=deepen(raw)
            im=im.resize((72,72),Image.Resampling.LANCZOS)
            im.save(dst/f"{n}-72-glyph.webp","WEBP",quality=88,method=4)
    print("generated",len(names),"high-resolution glyphs per theme")

if __name__=="__main__":
    main()
