"""Jiv 1.20.1: deep metallic red artwork and pre-baked, theme-neutral glow masks.

Run from the repo root after rendering icons:
  python scripts/deep_red_glow.py --source <directory containing the original jiv/static and installer files>
Use --from-git v1.20.0 to regenerate from that release. The source must be the original bright artwork;
the script never darkens already-darkened output.
"""
from __future__ import annotations
import argparse, io, json, subprocess, tarfile, tempfile
from pathlib import Path
from PIL import Image, ImageFilter, ImageChops

ROOT = Path(__file__).resolve().parent.parent

def clamp(v):
    return max(0.0, min(1.0, v))

def pixels(im):
    return list(im.get_flattened_data()) if hasattr(im, "get_flattened_data") else list(im.getdata())

def red_weight(r, g, b):
    chroma = r - max(g, b)
    return clamp((chroma - 18) / 38.0)

STOPS = [
    (0.00, (48, 2, 7)),
    (0.25, (88, 5, 11)),
    (0.50, (122, 10, 15)),
    (0.72, (151, 12, 21)),
    (0.86, (176, 15, 25)),
    (0.95, (214, 30, 38)),
    (1.00, (255, 92, 82)),
]

def palette(t):
    t = clamp(t)
    for (a, ca), (b, cb) in zip(STOPS, STOPS[1:]):
        if t <= b:
            f = (t-a)/(b-a)
            return tuple(ca[i] + (cb[i]-ca[i])*f for i in range(3))
    return STOPS[-1][1]

LUT = [palette(i/255) for i in range(256)]

def deepen(im, ivory=False):
    im = im.convert("RGBA")
    data = pixels(im)
    vals = sorted(r for r,g,b,a in data if a > 150 and red_weight(r,g,b) > .65)
    if not vals:
        return im
    lo = vals[int((len(vals)-1)*.05)]
    med = vals[int((len(vals)-1)*.50)]
    hi = vals[int((len(vals)-1)*.98)]
    out = []
    cache = {}
    for p in data:
        r,g,b,a = p
        if not a:
            out.append(p); continue
        key=(r,g,b)
        if key in cache:
            out.append((*cache[key],a)); continue
        w = red_weight(r,g,b)
        if w <= 0:
            cache[key]=key
            out.append(p); continue
        # Keep the median in the oxblood range regardless of the original lighting.
        if r <= med:
            t = .28 + .32 * clamp((r-lo)/max(1,med-lo))
            if r < lo:
                t = .28 * clamp(r/max(1,lo))
        else:
            f = clamp((r-med)/max(1,hi-med))
            t = .60 + .22*f
            if r > hi:
                t += .04
        # Original pale highlights become narrow, bright red specular reflections.
        spec = clamp((min(g,b)-25)/150.0) if r > max(med-8, 65) else 0
        t = max(t, .60 + .40*spec) if spec > .18 else t
        nr,ng,nb = LUT[int(round(clamp(t)*255))]
        c=(round(r+(nr-r)*w),round(g+(ng-g)*w),round(b+(nb-b)*w))
        cache[key]=c
        out.append((*c,a))
    res=Image.new("RGBA",im.size)
    res.putdata(out)
    return res

def glow_mask(im, refs):
    """Expanded 2x canvas containing a rim and bloom derived from the icon alpha."""
    im=im.convert("RGBA").resize((96,96),Image.Resampling.LANCZOS)
    data=pixels(im)
    outer=Image.new("L",(96,96))
    inner=Image.new("L",(96,96))
    outer.putdata([p[3] for p in data])
    inner.putdata([round(p[3]*red_weight(p[0],p[1],p[2])) for p in data])
    size=192
    off=(size-96)//2
    def pad(m):
        c=Image.new("L",(size,size),0); c.paste(m,(off,off)); return c
    o=pad(outer)
    i=pad(inner)
    rim=o.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.GaussianBlur(1.8))
    bloom=o.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(11))
    glyph=i.filter(ImageFilter.GaussianBlur(7))
    a=[]
    for rr,bb,gg in zip(pixels(rim),pixels(bloom),pixels(glyph)):
        v=max(rr, min(255,bb*1.65), min(255,gg*1.5))
        a.append(round(min(255,v)))
    # Fade the outer boundary so no square edge can appear.
    for y in range(size):
        for x in range(size):
            edge=min(x,y,size-1-x,size-1-y)
            if edge<8:
                a[y*size+x]=round(a[y*size+x]*edge/8)
    alpha=Image.new("L",(size,size));alpha.putdata(a)
    alpha=alpha.resize((64,64),Image.Resampling.LANCZOS)
    res=Image.new("RGBA",(64,64),(255,255,255,0))
    res.putalpha(alpha)
    return res

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--source",type=Path)
    ap.add_argument("--from-git")
    args=ap.parse_args()
    tmp=None
    source=args.source
    if args.from_git:
        tmp=tempfile.TemporaryDirectory(prefix="jiv-deep-red-")
        source=Path(tmp.name)
        blob=subprocess.check_output(["git","-C",str(ROOT),"archive",args.from_git,
            "jiv/static/icons3d","jiv/static/icons3d-ivory","jiv/static/icons3d-sprites",
            "jiv/static/icons3d-sprites-ivory","jiv/static/icons3d-cyan","jiv/static/icons3d-sprites-cyan",
            "jiv/static/icon.png","jiv/static/icon-ivory.png","jiv/static/favicon.png",
            "jiv/static/favicon-ivory.png","installer/jiv.ico"],)
        with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
            tf.extractall(source,filter="data")
    if source is None:
        ap.error("provide --source or --from-git")
    source=source.resolve()
    if source == ROOT:
        ap.error("source must be a separate copy of the original artwork")

    st=source/"jiv/static"
    dst=ROOT/"jiv/static"
    count=0
    for folder in ("icons3d","icons3d-ivory","icons3d-sprites","icons3d-sprites-ivory"):
        for p in sorted((st/folder).glob("*.webp")):
            with Image.open(p) as im:
                res=deepen(im,ivory="ivory" in folder)
            res.save(dst/folder/p.name,"WEBP",quality=90 if "sprites" not in folder else 82,method=4)
            count+=1
    for name in ("icon.png","icon-ivory.png","favicon.png","favicon-ivory.png"):
        with Image.open(st/name) as im:
            deepen(im,ivory="ivory" in name).save(dst/name,optimize=True)

    ico=source/"installer/jiv.ico"
    with Image.open(ico) as im:
        sizes=sorted(im.info.get("sizes",[(256,256)]))
        frames=[]
        for s in sizes:
            im.size=s
            im.load()
            frames.append(deepen(im.convert("RGBA")))
        frames[-1].save(ROOT/"installer/jiv.ico",format="ICO",sizes=sizes,append_images=frames[:-1])

    glow=dst/"icons3d-glow"
    glow.mkdir(parents=True,exist_ok=True)
    names=json.loads((dst/"icons3d/manifest.json").read_text())["icons"]
    for n in names:
        with Image.open(st/"icons3d"/f"{n}-96.webp") as im:
            glow_mask(im,None).save(glow/f"{n}.webp","WEBP",quality=85,method=4)
        with Image.open(st/"icons3d"/f"{n}-24.webp") as im:
            glow_mask(im,None).save(glow/f"{n}-small.webp","WEBP",quality=85,method=4)
    (glow/"manifest.json").write_text(json.dumps({"version":"1.20.1","scale":2.0,"icons":names},indent=2)+"\n")
    print(f"Retinted {count} icon images and logos; generated {len(names)*2} glow masks")
    if tmp: tmp.cleanup()

if __name__=="__main__":
    main()
