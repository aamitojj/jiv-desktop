"""Generate the cyan/silver 3D icon variant for Jiv's Jarvis theme from the Blender-rendered 3D set.

Preserves all Cycles bevels, specular highlights, dark-steel plates and alpha channels while
shifting the glossy red metal glyphs to luminous cyan (#00d8ff) and cooling the dark steel
plates slightly to deep navy-silver.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "jiv" / "static" / "icons3d"
DST_DIR = ROOT / "jiv" / "static" / "icons3d-cyan"


def tint_image_cyan(im: Image.Image) -> Image.Image:
    rgba = im.convert("RGBA")
    px = rgba.load()
    w, h = rgba.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            # Measure how "red metallic" vs "dark neutral steel" this pixel is
            mx = max(r, g, b)
            mn = min(r, g, b)
            sat = (mx - mn) / mx if mx > 0 else 0.0
            if r >= g and r >= b and sat > 0.14:
                # Glossy red metal -> luminous cyan (#00d8ff) with silver speculars preserved
                # Specular highlights (high g, b) stay crisp ice-white; saturated red becomes bright cyan
                nr = int(min(255, b * 0.65 + mn * 0.35))
                ng = int(min(255, r * 0.85 + g * 0.18))
                nb = int(min(255, r * 1.04 + b * 0.10))
                px[x, y] = (nr, ng, nb, a)
            else:
                # Dark neutral steel -> cool navy-silver plate
                nr = int(max(0, r * 0.88))
                ng = int(min(255, g * 0.98 + 4))
                nb = int(min(255, b * 1.14 + 9))
                px[x, y] = (nr, ng, nb, a)
    return rgba


def main():
    DST_DIR.mkdir(parents=True, exist_ok=True)
    count = 0
    for p in sorted(SRC_DIR.glob("*.webp")):
        out = DST_DIR / p.name
        with Image.open(p) as im:
            tint_image_cyan(im).save(out, "WEBP", quality=92, method=4)
        count += 1
    manifest = SRC_DIR / "manifest.json"
    if manifest.exists():
        shutil.copy2(manifest, DST_DIR / "manifest.json")

    # Cyan app emblem (for brand header & boot screen in Jarvis theme)
    for name, out_name in (("icon.png", "icon-cyan.png"), ("favicon.png", "favicon-cyan.png")):
        src = ROOT / "jiv" / "static" / name
        if src.exists():
            with Image.open(src) as im:
                tint_image_cyan(im).save(ROOT / "jiv" / "static" / out_name, optimize=True)
    print(f"Tinted {count} 3D icons to {DST_DIR} + cyan emblems")


if __name__ == "__main__":
    main()
