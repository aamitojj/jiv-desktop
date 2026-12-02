"""1.8.0 design checks: local fonts, no CDN, icon set integrity, app icon sizes, contrast."""
import os, re, struct, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = os.path.join(ROOT, "jiv", "static")
sys.path.insert(0, ROOT)
fails = []
def check(c, m):
    print(("ok   " if c else "FAIL ") + m)
    if not c: fails.append(m)

# fonts bundled locally
fonts = os.listdir(os.path.join(S, "fonts"))
for f in ("orbitron.woff2", "chakrapetch-400.woff2", "jetbrainsmono.woff2", "OFL-NOTICE.txt"):
    check(f in fonts, "font file " + f)
check(sum(os.path.getsize(os.path.join(S, "fonts", f)) for f in fonts) < 400_000, "fonts under 400 KB total")

# no external URLs loaded by the UI
for fn in ("index.html", "style.css", "icons.js", "boot.js"):
    t = open(os.path.join(S, fn), encoding="utf-8").read()
    ext = re.findall(r"""(?:src|href)=["']https?://|url\(\s*["']?https?://|@import\s+url\(\s*["']?https?://""", t)
    check(not ext, fn + " loads nothing from the network")
css = open(os.path.join(S, "style.css"), encoding="utf-8").read()
for m in re.findall(r"url\(([^)]+)\)", css):
    m = m.strip("'\" ")
    if m.startswith("data:") or m.startswith("#"): continue
    check(os.path.exists(os.path.normpath(os.path.join(S, m.replace("/static/", "")))), "css asset exists: " + m)

# icons: every <use href="#i-x"> in html and every alias target exists
js = open(os.path.join(S, "icons.js"), encoding="utf-8").read()
names = set(re.findall(r"^\s*['\"]?([a-z0-9-]+)['\"]?\s*:\s*['\"`]", js, re.M))
html = open(os.path.join(S, "index.html"), encoding="utf-8").read()
used = set(re.findall(r'href="#i-([a-z0-9-]+)"', html))
check(len(names) >= 40, "icon set has %d icons" % len(names))
check(not (used - names), "all icons used in index.html exist: %s" % sorted(used - names))
check("<script src=\"/static/icons.js\">" in html.replace("'", '"') or "icons.js" in html, "icons.js is loaded")
check(not re.search(r"[\U0001F300-\U0001FAFF\u2600-\u26FF]", html), "no emoji left in index.html")

# app icon
ico = open(os.path.join(ROOT, "installer", "jiv.ico"), "rb").read()
n = struct.unpack("<H", ico[4:6])[0]
sizes = sorted({(ico[6 + 16 * i] or 256) for i in range(n)})
check(sizes[:1] == [16] and 256 in sizes and n >= 6, "jiv.ico sizes %s" % sizes)
check(os.path.getsize(os.path.join(S, "favicon.png")) > 200, "favicon.png present")

# contrast (WCAG AA 4.5) of key pairs
def lin(c):
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
def L(h):
    h = h.lstrip("#"); r, g, b = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return .2126 * lin(r) + .7152 * lin(g) + .0722 * lin(b)
def cr(a, b):
    x, y = sorted([L(a), L(b)], reverse=True); return (x + .05) / (y + .05)
for fg, bg, nm in [("#f3eceb", "#0a0a0a", "text/base"), ("#c1a9a6", "#1d0f11", "muted/panel2"), ("#ff1a1a", "#0a0a0a", "accent/base"),
                   ("#6dffc8", "#0a0a0a", "gain/base"), ("#ff3b3b", "#130a0b", "loss/panel"), ("#ffffff", "#e10600", "white/red button"),
                   ("#1a0c0d", "#e9e6e5", "light text/bg"), ("#5d4547", "#e8e2e1", "light muted/panel2")]:
    check(cr(fg, bg) >= 4.5, "contrast %s = %.1f" % (nm, cr(fg, bg)))
print("FAILED: %d" % len(fails) if fails else "ALL OK")
sys.exit(1 if fails else 0)
