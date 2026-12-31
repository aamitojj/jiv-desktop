"""Generate the Ivory-friendly light-plate red 3D icon set from the Blender-rendered icons3d set.

Preserves all Cycles bevels, specular highlights, glossy crimson-red metal glyphs and alpha channels,
while lifting the dark neutral steel plates to smooth warm porcelain-silver plates so they look crisp
and never muddy on off-white (#FAF9F6) surfaces.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "jiv" / "static" / "icons3d"
DST_DIR = ROOT / "jiv" / "static" / "icons3d-ivory"


def tint_image_ivory(im: Image.Image) -> Image.Image:
    rgba = im.convert("RGBA")
    px = rgba.load()
    w, h = rgba.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            # True red metal glyph has strong absolute red chroma (r - max(g, b)),
            # whereas dark steel plate with subtle red bounce light has low chroma (< 32).
            chroma = r - max(g, b)
            # Smoothly blend between plate (w_red=0) and red metal glyph (w_red=1)
            if chroma <= 28:
                w_red = 0.0
            elif chroma >= 64:
                w_red = 1.0
            else:
                w_red = (chroma - 28.0) / 36.0

            # Red metal target: crisp live Jarvis crimson-red with bright speculars preserved
            rr = min(255.0, r * 1.02)
            rg = max(0.0, g * 0.78)
            rb = max(0.0, b * 0.78)

            # Plate target: smooth warm porcelain-silver preserving 3D Cycles shading & bevels
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            # Lift dark plate (lum ~18..140) smoothly to light porcelain (192..246),
            # keeping darker bottom bevel slightly shaded (~185) and bright specular rim (~252)
            if lum < 160.0:
                t = max(0.0, min(1.0, lum / 160.0))
                nl = 186.0 + (t ** 0.85) * 58.0  # 186..244
            else:
                t = (lum - 160.0) / 95.0
                nl = 244.0 + t * 11.0  # 244..255
            pr = min(255.0, nl + 2.0)
            pg = min(255.0, nl + 1.0)
            pb = min(255.0, nl - 2.0)

            nr = int(round(pr * (1.0 - w_red) + rr * w_red))
            ng = int(round(pg * (1.0 - w_red) + rg * w_red))
            nb = int(round(pb * (1.0 - w_red) + rb * w_red))
            px[x, y] = (nr, ng, nb, a)
    return rgba


def main():
    DST_DIR.mkdir(parents=True, exist_ok=True)
    count = 0
    for p in sorted(SRC_DIR.glob("*.webp")):
        out = DST_DIR / p.name
        with Image.open(p) as im:
            tint_image_ivory(im).save(out, "WEBP", quality=92, method=4)
        count += 1
    manifest = SRC_DIR / "manifest.json"
    if manifest.exists():
        shutil.copy2(manifest, DST_DIR / "manifest.json")

    for name, out_name in (("icon.png", "icon-ivory.png"), ("favicon.png", "favicon-ivory.png")):
        src = ROOT / "jiv" / "static" / name
        if src.exists():
            with Image.open(src) as im:
                tint_image_ivory(im).save(ROOT / "jiv" / "static" / out_name, optimize=True)
    print(f"Generated {count} Ivory light-plate red 3D icons in {DST_DIR} + ivory emblems")


if __name__ == "__main__":
    main()
