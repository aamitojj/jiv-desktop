"""Draws the Jiv 1.8 app icon (a faceted, mechanical red J on a chamfered dark-steel plate) from one set of polygons and
writes: jiv/static/icon.svg, jiv/static/favicon.png, installer/jiv-icon.svg, installer/jiv.ico (16..256) and the NSIS bitmaps.
Needs Pillow (dev only). Original artwork; no third-party marks. Run: python scripts/make_icons.py"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
ROOT = Path(__file__).resolve().parent.parent
PLATE = [(44, 6), (212, 6), (250, 44), (250, 212), (212, 250), (44, 250), (6, 212), (6, 44)]
INNER = [(50, 20), (206, 20), (236, 50), (236, 206), (206, 236), (50, 236), (20, 206), (20, 50)]
# J facets: (points, fill)
FACETS = [
    ([(96, 52), (204, 52), (204, 80), (96, 80)], "#ff1a1a"),                                  # top bar
    ([(96, 52), (204, 52), (192, 62), (108, 62)], "#ff6a5c"),                                 # bar bevel (light)
    ([(154, 80), (190, 80), (190, 176), (154, 166)], "#e10600"),                              # stem
    ([(172, 80), (190, 80), (190, 176), (172, 171)], "#a80000"),                              # stem shade
    ([(154, 166), (190, 176), (164, 208), (128, 208)], "#c40a00"),                            # lower right
    ([(70, 208), (128, 208), (110, 180), (96, 166)], "#7a0000"),                              # lower left (dark)
    ([(128, 208), (164, 208), (154, 166), (138, 180), (110, 180)], "#e10600"),                # base
    ([(66, 142), (96, 142), (96, 166), (70, 208), (66, 178)], "#ff3b2f"),                     # hook tip
]
TICKS = [[(30, 52), (30, 30), (52, 30)], [(226, 52), (226, 30), (204, 30)], [(30, 204), (30, 226), (52, 226)], [(226, 204), (226, 226), (204, 226)]]
STEEL, DARK, RED, DEEP = "#8d9399", "#0c0506", "#ff1a1a", "#7a0000"

def svg():
    pts = lambda p: " ".join(f"{x},{y}" for x, y in p)
    o = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" width="256" height="256">',
         '<title>Jiv</title>',
         '<defs><linearGradient id="plate" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#2b2f33"/><stop offset=".5" stop-color="#121416"/><stop offset="1" stop-color="#1c0708"/></linearGradient>',
         '<filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="5" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>',
         f'<polygon points="{pts(PLATE)}" fill="url(#plate)" stroke="{RED}" stroke-width="5" stroke-linejoin="miter"/>',
         f'<polygon points="{pts(INNER)}" fill="{DARK}" stroke="{DEEP}" stroke-width="2"/>']
    for t in TICKS:
        o.append(f'<polyline points="{pts(t)}" fill="none" stroke="{STEEL}" stroke-width="3" stroke-linejoin="miter"/>')
    o.append('<g id="j" filter="url(#glow)">')
    for p, c in FACETS:
        o.append(f'<polygon points="{pts(p)}" fill="{c}"/>')
    o.append('</g>')
    o.append(f'<rect x="118" y="64" width="14" height="4" fill="#fff" opacity=".9"/>')
    o.append('</svg>')
    return "\n".join(o)

def raster(size=256, ss=4):
    S = size * ss; k = S / 256
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    sc = lambda p: [(x * k, y * k) for x, y in p]
    # plate with a diagonal steel gradient
    grad = Image.new("RGBA", (S, S)); gd = ImageDraw.Draw(grad)
    for i in range(S * 2):
        t = i / (S * 2); c = (int(43 - 31 * min(1, t * 2)), int(47 - 29 * min(1, t * 2)), int(51 - 33 * min(1, t * 2))) if t < .5 else (int(12 + 16 * (t - .5) * 2), int(18 - 11 * (t - .5) * 2), int(18 - 10 * (t - .5) * 2))
        gd.line([(i, 0), (0, i)], fill=c + (255,), width=2)
    mask = Image.new("L", (S, S), 0); ImageDraw.Draw(mask).polygon(sc(PLATE), fill=255)
    im.paste(grad, (0, 0), mask)
    d.polygon(sc(PLATE), outline=RED, width=int(5 * k))
    d.polygon(sc(INNER), fill=DARK, outline=DEEP, width=max(1, int(2 * k)))
    for t in TICKS: d.line(sc(t), fill=STEEL, width=int(3 * k), joint="curve")
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0)); gdw = ImageDraw.Draw(glow)
    for p, c in FACETS: gdw.polygon(sc(p), fill=(255, 26, 26, 150))
    from PIL import ImageFilter
    im = Image.alpha_composite(im, glow.filter(ImageFilter.GaussianBlur(5 * k)))
    d = ImageDraw.Draw(im)
    for p, c in FACETS: d.polygon(sc(p), fill=c)
    d.rectangle([118 * k, 64 * k, 132 * k, 68 * k], fill=(255, 255, 255, 230))
    return im.resize((size, size), Image.LANCZOS)

def font(sz, bold=True):
    try: return ImageFont.truetype(str(ROOT / "jiv/static/fonts/__none__"), sz)
    except Exception: pass
    for p in ("/usr/share/fonts/truetype/sand-box/google/Orbitron/Orbitron-VariableFont_wght.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"):
        try: return ImageFont.truetype(p, sz)
        except Exception: pass
    return ImageFont.load_default()

def hud_bg(w, h):
    im = Image.new("RGB", (w, h), (10, 10, 10)); d = ImageDraw.Draw(im)
    for y in range(h):                                   # vertical dark-red falloff
        t = y / h; d.line([(0, y), (w, y)], fill=(int(10 + 22 * (1 - t)), 6, 7))
    for x in range(0, w, 12): d.line([(x, 0), (x, h)], fill=(30, 10, 11))
    for y in range(0, h, 12): d.line([(0, y), (w, y)], fill=(30, 10, 11))
    for y in range(0, h, 3): d.line([(0, y), (w, y)], fill=(12, 6, 6))
    return im

def bitmaps():
    j = raster(256)
    h = hud_bg(150, 57); jj = j.resize((44, 44), Image.LANCZOS); h.paste(jj, (100, 6), jj)
    d = ImageDraw.Draw(h); d.line([(0, 56), (150, 56)], fill=(255, 26, 26)); d.polygon([(0, 0), (14, 0), (0, 14)], fill=(255, 26, 26))
    h.save(ROOT / "installer/header.bmp")
    w = hud_bg(164, 314); jw = j.resize((120, 120), Image.LANCZOS); w.paste(jw, (22, 52), jw)
    d = ImageDraw.Draw(w)
    d.rectangle([0, 0, 163, 313], outline=(122, 0, 0)); d.rectangle([4, 4, 159, 309], outline=(60, 8, 10))
    f1, f2 = font(22), font(10)
    d.text((22, 190), "JIV", font=f1, fill=(255, 26, 26)); d.text((22, 220), "DESKTOP", font=font(13), fill=(235, 225, 223))
    d.text((22, 248), "LOCAL AI AGENT", font=f2, fill=(141, 147, 153)); d.line([(22, 242), (140, 242)], fill=(255, 26, 26))
    for (x, y, dx, dy) in ((10, 10, 1, 1), (153, 10, -1, 1), (10, 303, 1, -1), (153, 303, -1, -1)):
        d.line([(x, y), (x + 12 * dx, y)], fill=(255, 26, 26), width=2); d.line([(x, y), (x, y + 12 * dy)], fill=(255, 26, 26), width=2)
    w.save(ROOT / "installer/welcome.bmp")

if __name__ == "__main__":
    s = svg()
    for p in ("jiv/static/icon.svg", "installer/jiv-icon.svg"): (ROOT / p).write_text(s, "utf-8")
    big = raster(256)
    big.resize((64, 64), Image.LANCZOS).save(ROOT / "jiv/static/favicon.png")
    big.save(ROOT / "installer/jiv.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    big.save("/tmp/jiv-icon-256.png")
    bitmaps()
    print("icons written")
