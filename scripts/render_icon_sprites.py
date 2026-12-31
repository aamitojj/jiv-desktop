"""Render 12-frame ±25° turntable 3D sprite sheets for all Jiv icons with Blender (Cycles CPU).

Reuses the exact traced SVGs, materials, plate, and lighting from scripts/render_icons_3d.py,
then derives Ivory (light porcelain plate) and Jarvis (cyan/silver) sprite sheets in one pass.

Run with Blender:
  /workspace/jiv-3d-work/blender-4.2.3-linux-x64/blender -b --factory-startup --python scripts/render_icon_sprites.py -- --samples 16
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON_JS = ROOT / "jiv" / "static" / "icons.js"
TRACED = ROOT / "assets" / "icons3d" / "traced"
OUT_RED = ROOT / "jiv" / "static" / "icons3d-sprites"
OUT_IVORY = ROOT / "jiv" / "static" / "icons3d-sprites-ivory"
OUT_CYAN = ROOT / "jiv" / "static" / "icons3d-sprites-cyan"

FRAMES = 12
FRAME_SIZE = 48
RENDER_SIZE = 72
ANGLE_DEG = 25.0

RED = (1.0, 0.07, 0.035)
STEEL = (0.050, 0.055, 0.060)
PLATE_SIZE = 2.20
PLATE_CUT = 0.36
PLATE_DEPTH = 0.18
ICON_FIT = 1.46
EXTRUDE = 0.11
BEVEL = 0.012
CAMERA_LOC = (0.70, -1.35, 3.20)
ORTHO_SCALE = 2.95


def icon_sources():
    text = ICON_JS.read_text(encoding="utf-8").split("const JIV_ICON_ALIASES")[0]
    items = re.findall(r"^  ([a-z]+): '(.*)',?$", text, re.M)
    return [n for n, _ in items]


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser()
    p.add_argument("--only", default="", help="comma-separated icon names")
    p.add_argument("--samples", type=int, default=16)
    p.add_argument("--skip-render", action="store_true", help="only rebuild ivory/cyan tints from existing red sprites")
    return p.parse_args(argv)


def render_in_blender(names, samples):
    import bpy
    import bmesh
    from mathutils import Vector

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 3
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 2
    scene.cycles.transmission_bounces = 0
    scene.cycles.transparent_max_bounces = 2
    scene.render.resolution_x = RENDER_SIZE
    scene.render.resolution_y = RENDER_SIZE
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "AgX"

    world = bpy.data.worlds.new("w")
    scene.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.04, 0.04, 0.045, 1.0)
        bg.inputs["Strength"].default_value = 0.7

    # Camera
    cam_d = bpy.data.cameras.new("cam")
    cam_d.type = "ORTHO"
    cam_d.ortho_scale = ORTHO_SCALE
    cam = bpy.data.objects.new("cam", cam_d)
    scene.collection.objects.link(cam)
    cam.location = CAMERA_LOC
    direction = Vector((0, 0, 0.04)) - Vector(CAMERA_LOC)
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam

    # 3-point lighting matching render_icons_3d.py
    def add_area(name, loc, energy, size, color=(1, 1, 1)):
        ld = bpy.data.lights.new(name, "AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        lo = bpy.data.objects.new(name, ld)
        scene.collection.objects.link(lo)
        lo.location = loc
        lo.rotation_euler = (Vector((0, 0, 0)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()

    add_area("key", (2.4, -2.0, 4.2), 260, 2.8, (1.0, 0.96, 0.94))
    add_area("fill", (-3.0, -1.2, 2.6), 95, 3.2, (0.86, 0.90, 1.0))
    add_area("rim", (-0.6, 3.2, 2.8), 170, 2.4, (0.96, 0.97, 1.0))

    # Materials
    def make_mat(name, col, met, rough):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (*col, 1.0)
        b.inputs["Metallic"].default_value = met
        b.inputs["Roughness"].default_value = rough
        return m

    red_mat = make_mat("red", RED, 0.86, 0.22)
    steel_mat = make_mat("steel", STEEL, 0.72, 0.36)

    # Parent empty for clean turntable rotation
    pivot = bpy.data.objects.new("pivot", None)
    scene.collection.objects.link(pivot)

    # Chamfered octagonal plate parented to pivot
    h = PLATE_SIZE / 2.0
    c = PLATE_CUT
    pts = [
        (-h + c, -h), (h - c, -h), (h, -h + c), (h, h - c),
        (h - c, h), (-h + c, h), (-h, h - c), (-h, -h + c),
    ]
    pm = bpy.data.meshes.new("plate")
    bm = bmesh.new()
    bm.faces.new([bm.verts.new((x, y, 0.0)) for x, y in pts])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(pm)
    bm.free()
    plate = bpy.data.objects.new("plate", pm)
    scene.collection.objects.link(plate)
    plate.parent = pivot
    sol = plate.modifiers.new("solid", "SOLIDIFY")
    sol.thickness = PLATE_DEPTH
    sol.offset = -1
    bev = plate.modifiers.new("bevel", "BEVEL")
    bev.width = 0.04
    bev.segments = 2
    bev.limit_method = "ANGLE"
    plate.data.materials.append(steel_mat)

    def bounds_xy(obj):
        bpy.context.view_layer.update()
        cs = [obj.matrix_world @ Vector(v) for v in obj.bound_box]
        return min(v.x for v in cs), max(v.x for v in cs), min(v.y for v in cs), max(v.y for v in cs)

    def import_icon(svg_path):
        before = set(bpy.data.objects)
        bpy.ops.import_curve.svg(filepath=str(svg_path))
        added = [o for o in bpy.data.objects if o not in before and o.type == "CURVE"]
        if not added:
            return None
        for o in added:
            o.select_set(True)
        bpy.context.view_layer.objects.active = added[0]
        if len(added) > 1:
            bpy.ops.object.join()
        icon = bpy.context.view_layer.objects.active
        icon.data.dimensions = "2D"
        icon.data.fill_mode = "BOTH"
        bpy.ops.object.convert(target="MESH")
        icon = bpy.context.view_layer.objects.active
        x0, x1, y0, y1 = bounds_xy(icon)
        w, ht = max(x1 - x0, 1e-6), max(y1 - y0, 1e-6)
        sc = ICON_FIT / max(w, ht)
        icon.scale = (sc, sc, 1.0)
        bpy.context.view_layer.update()
        x0, x1, y0, y1 = bounds_xy(icon)
        icon.location.x -= (x0 + x1) / 2.0
        icon.location.y -= (y0 + y1) / 2.0
        icon.location.z = 0.006
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        s = icon.modifiers.new("solid", "SOLIDIFY")
        s.thickness = EXTRUDE
        s.offset = 1
        b = icon.modifiers.new("bevel", "BEVEL")
        b.width = BEVEL
        b.segments = 2
        b.limit_method = "ANGLE"
        icon.data.materials.clear()
        icon.data.materials.append(red_mat)
        icon.parent = pivot
        return icon

    raw_dir = Path(tempfile.mkdtemp(prefix="jiv-sprites-"))
    angles = [math.radians(-ANGLE_DEG + (2.0 * ANGLE_DEG * i / (FRAMES - 1))) for i in range(FRAMES)]

    for idx, name in enumerate(names, 1):
        svg = TRACED / f"{name}-detail.svg"
        if not svg.exists():
            print("MISSING traced svg:", svg, flush=True)
            continue
        pivot.rotation_euler = (0.0, 0.0, 0.0)
        icon = import_icon(svg)
        if not icon:
            continue
        for fi, ang in enumerate(angles):
            pivot.rotation_euler = (math.radians(math.sin(ang) * 6.0), ang, 0.0)
            scene.render.filepath = str(raw_dir / f"{name}-{fi:02d}.png")
            bpy.ops.render.render(write_still=True)
        bpy.data.objects.remove(icon, do_unlink=True)
        print(f"rendered sprite {idx}/{len(names)}: {name}", flush=True)

    return raw_dir


def assemble_and_tint(names, raw_dir):
    # Use PIL from /workspace/jiv-venv if Blender python lacks PIL
    import subprocess
    helper = Path("/tmp/assemble_sprites_pil.py")
    helper.write_text(f'''import json
from pathlib import Path
from PIL import Image

OUT_RED = Path({str(OUT_RED)!r})
OUT_IVORY = Path({str(OUT_IVORY)!r})
OUT_CYAN = Path({str(OUT_CYAN)!r})
RAW = Path({str(raw_dir)!r}) if {str(raw_dir)!r} else None
FRAMES = {FRAMES}
FS = {FRAME_SIZE}
NAMES = {names!r}

for d in (OUT_RED, OUT_IVORY, OUT_CYAN):
    d.mkdir(parents=True, exist_ok=True)

def tint_ivory(img):
    im = img.convert("RGBA")
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            chroma = r - max(g, b)
            t = max(0.0, min(1.0, (chroma - 14.0) / 36.0))
            if t < 0.999:
                lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
                lr = int(min(255, 224 + lum * 42))
                lg = int(min(255, 220 + lum * 40))
                lb = int(min(255, 214 + lum * 38))
                nr = int(lr * (1.0 - t) + min(255, r * 1.06) * t)
                ng = int(lg * (1.0 - t) + g * 0.85 * t)
                nb = int(lb * (1.0 - t) + b * 0.85 * t)
                px[x, y] = (nr, ng, nb, a)
            else:
                px[x, y] = (min(255, int(r * 1.06)), int(g * 0.85), int(b * 0.85), a)
    return im

def tint_cyan(img):
    im = img.convert("RGBA")
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            chroma = r - max(g, b)
            if chroma > 18:
                px[x, y] = (int(g * 0.55), min(255, int(r * 0.88 + g * 0.15)), min(255, int(r * 1.04)), a)
            else:
                px[x, y] = (int(r * 0.85), int(g * 0.95), min(255, int(b * 1.15)), a)
    return im

built = []
for name in NAMES:
    red_path = OUT_RED / f"{{name}}.webp"
    if RAW and (RAW / f"{{name}}-00.png").exists():
        strip = Image.new("RGBA", (FS * FRAMES, FS), (0, 0, 0, 0))
        for fi in range(FRAMES):
            fimg = Image.open(RAW / f"{{name}}-{{fi:02d}}.png").convert("RGBA").resize((FS, FS), Image.LANCZOS)
            strip.paste(fimg, (fi * FS, 0))
        strip.save(red_path, "WEBP", quality=78, method=6)
    if red_path.exists():
        strip = Image.open(red_path).convert("RGBA")
        tint_ivory(strip).save(OUT_IVORY / f"{{name}}.webp", "WEBP", quality=78, method=6)
        tint_cyan(strip).save(OUT_CYAN / f"{{name}}.webp", "WEBP", quality=78, method=6)
        built.append(name)

all_icons = sorted(p.stem for p in OUT_RED.glob("*.webp"))
man = {{
    "version": "1.20.0",
    "frames": FRAMES,
    "frameSize": FS,
    "angleDeg": {ANGLE_DEG},
    "icons": all_icons,
}}
for d in (OUT_RED, OUT_IVORY, OUT_CYAN):
    (d / "manifest.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
print("Assembled & tinted", len(built), "sprites; total in manifest:", len(all_icons))
''', encoding="utf-8")
    py = "/workspace/jiv-venv/bin/python" if Path("/workspace/jiv-venv/bin/python").exists() else sys.executable
    subprocess.run([py, str(helper)], check=True)


def main():
    args = parse_args()
    names = icon_sources()
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        names = [n for n in names if n in want]
    raw_dir = None if args.skip_render else render_in_blender(names, args.samples)
    assemble_and_tint(names, raw_dir)


if __name__ == "__main__":
    main()
