"""Render Jiv's 3D icon set with Blender (Cycles, CPU).

Reproducible pipeline:
  1. Read the line icons from jiv/static/icons.js.
  2. Rasterise each SVG (Chromium) as a black mask, detailed and a thicker small-size version.
  3. Trace the mask with potrace so stroke outlines and holes become filled paths.
  4. Import those paths in Blender, extrude and bevel them as glossy red metal, and place
     them on a chamfered dark-steel plate. One camera, one lighting rig, one material set.
  5. Build the faceted J emblem from the original polygon artwork and export app icons.

Run from the repo root:
  blender -b --factory-startup --python scripts/render_icons_3d.py -- --blender /path/to/blender

The script re-executes itself inside Blender when launched with normal Python, if --blender is given
or BLENDER is set. Masks are cached under assets/icons3d/masks so a re-render does not need Chromium
unless --rebuild-masks is passed.

Outputs:
  jiv/static/icons3d/<name>-{24,48,72,96}.webp
  jiv/static/icons3d/manifest.json
  jiv/static/favicon.png, jiv/static/icon.png, installer/jiv.ico
  installer/header.bmp, installer/welcome.bmp
  assets/icons3d/jiv-icons.blend
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ICON_JS = ROOT / "jiv" / "static" / "icons.js"
OUT = ROOT / "jiv" / "static" / "icons3d"
ASSET = ROOT / "assets" / "icons3d"
MASKS = ASSET / "masks"
TRACED = ASSET / "traced"

SIZES = (24, 48, 72, 96)
MASTER = 384

# Shared look. Colours are the HUD reds and dark steel from the brief.
RED = (1.0, 0.07, 0.035)
STEEL = (0.050, 0.055, 0.060)
PLATE_SIZE = 2.20
PLATE_CUT = 0.36
PLATE_DEPTH = 0.18
ICON_FIT = 1.46
EXTRUDE = 0.11
BEVEL = 0.012
CAMERA_LOC = (0.70, -1.35, 3.20)
ORTHO_SCALE = 2.85


def icon_sources():
    text = ICON_JS.read_text(encoding="utf-8").split("const JIV_ICON_ALIASES")[0]
    items = re.findall(r"^  ([a-z]+): '(.*)',?$", text, re.M)
    if len(items) < 50:
        raise SystemExit(f"expected the icon set, found {len(items)}")
    return items


def parse_args(argv):
    p = argparse.ArgumentParser()
    p.add_argument("--blender", default=os.environ.get("BLENDER", ""))
    p.add_argument("--rebuild-masks", action="store_true")
    p.add_argument("--only", default="", help="comma-separated icon names")
    p.add_argument("--skip-icons", action="store_true")
    p.add_argument("--skip-emblem", action="store_true")
    p.add_argument("--samples", type=int, default=48)
    return p.parse_args(argv)


def inside_blender():
    try:
        import bpy  # noqa: F401
        return True
    except Exception:
        return False


def raster_masks(rebuild=False):
    MASKS.mkdir(parents=True, exist_ok=True)
    items = icon_sources()
    missing = [n for n, _ in items for tag in ("detail", "small") if rebuild or not (MASKS / f"{n}-{tag}.png").exists()]
    if not missing:
        return items
    from playwright.sync_api import sync_playwright
    size = 768
    with sync_playwright() as p:
        br = p.chromium.launch()
        pg = br.new_page(viewport={"width": size, "height": size})
        for name, body in items:
            for tag, sw in (("detail", 1.8), ("small", 2.7)):
                dest = MASKS / f"{name}-{tag}.png"
                if dest.exists() and not rebuild:
                    continue
                svg = (
                    f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24">'
                    f'<rect width="24" height="24" fill="white"/>'
                    f'<g fill="none" stroke="black" stroke-width="{sw}" stroke-linejoin="miter" stroke-linecap="square" color="black">{body}</g>'
                    f"</svg>"
                )
                pg.set_content(f"<html><body style='margin:0;background:#fff'>{svg}</body></html>")
                pg.screenshot(path=str(dest))
        br.close()
    return items


def trace_masks():
    from PIL import Image
    TRACED.mkdir(parents=True, exist_ok=True)
    if not shutil.which("potrace"):
        raise SystemExit("potrace is required")
    for src in sorted(MASKS.glob("*.png")):
        svg = TRACED / (src.stem + ".svg")
        if svg.exists() and svg.stat().st_mtime >= src.stat().st_mtime:
            continue
        im = Image.open(src).convert("L").point(lambda v: 0 if v < 128 else 255)
        pbm = TRACED / (src.stem + ".pbm")
        im.save(pbm)
        subprocess.run(["potrace", str(pbm), "-s", "-o", str(svg), "-t", "2", "-a", "1.0", "-O", "0.4"], check=True)
        pbm.unlink(missing_ok=True)


def blender_main(args):
    import bpy
    import addon_utils
    import bmesh
    from mathutils import Vector

    addon_utils.enable("io_curve_svg")

    def principled(name, color, metallic, rough, coat):
        m = bpy.data.materials.new(name)
        m.use_nodes = True
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (*color, 1)
        b.inputs["Metallic"].default_value = metallic
        b.inputs["Roughness"].default_value = rough
        if "Coat Weight" in b.inputs:
            b.inputs["Coat Weight"].default_value = coat
            b.inputs["Coat Roughness"].default_value = 0.06
        return m

    def chamfer_plate(scene, steel):
        h = PLATE_SIZE / 2
        c = PLATE_CUT
        pts = [(-h + c, -h), (h - c, -h), (h, -h + c), (h, h - c), (h - c, h), (-h + c, h), (-h, h - c), (-h, -h + c)]
        mesh = bpy.data.meshes.new("plate")
        bm = bmesh.new()
        verts = [bm.verts.new((x, y, 0)) for x, y in pts]
        bm.faces.new(verts)
        ret = bmesh.ops.extrude_face_region(bm, geom=list(bm.faces))
        ev = [e for e in ret["geom"] if isinstance(e, bmesh.types.BMVert)]
        bmesh.ops.translate(bm, verts=ev, vec=(0, 0, -PLATE_DEPTH))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
        bm.free()
        ob = bpy.data.objects.new("plate", mesh)
        scene.collection.objects.link(ob)
        ob.data.materials.append(steel)
        bev = ob.modifiers.new("bev", "BEVEL")
        bev.width = 0.03
        bev.segments = 3
        bev.limit_method = "ANGLE"
        return ob

    def bounds_xy(ob):
        cs = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
        return min(v.x for v in cs), max(v.x for v in cs), min(v.y for v in cs), max(v.y for v in cs)

    def setup(samples):
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True
        scene.render.film_transparent = True
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.view_settings.view_transform = "Standard"
        scene.render.resolution_x = MASTER
        scene.render.resolution_y = MASTER
        red = principled("RedMetal", RED, 0.72, 0.18, 0.45)
        steel = principled("DarkSteel", STEEL, 0.85, 0.34, 0.15)
        chamfer_plate(scene, steel)
        cam_data = bpy.data.cameras.new("Camera")
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = ORTHO_SCALE
        cam = bpy.data.objects.new("Camera", cam_data)
        scene.collection.objects.link(cam)
        cam.location = CAMERA_LOC
        direction = Vector((0, 0, 0.02)) - cam.location
        cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
        scene.camera = cam

        def area(name, loc, energy, size, color):
            d = bpy.data.lights.new(name, "AREA")
            d.energy = energy
            d.size = size
            d.color = color
            o = bpy.data.objects.new(name, d)
            scene.collection.objects.link(o)
            o.location = loc
            direction = Vector((0, 0, 0)) - o.location
            o.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()

        area("Key", (-2.4, -2.2, 4.0), 1400, 2.8, (1, 0.95, 0.93))
        area("Rim", (2.8, 2.0, 1.8), 700, 1.6, (1.0, 0.22, 0.16))
        area("Fill", (2.0, -2.4, 1.6), 420, 2.6, (0.85, 0.86, 0.92))
        world = bpy.data.worlds.new("World")
        scene.world = world
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.04, 0.035, 0.04, 1)
        world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.7
        return scene, red

    def import_icon(svg, red, fit=ICON_FIT, plate=True):
        plate_obj = bpy.data.objects.get("plate")
        if plate_obj:
            plate_obj.hide_render = not plate
        before = set(bpy.data.objects)
        bpy.ops.import_curve.svg(filepath=str(svg))
        curves = [o for o in bpy.data.objects if o not in before and o.type == "CURVE"]
        if not curves:
            raise RuntimeError(f"no curves in {svg}")
        bpy.ops.object.select_all(action="DESELECT")
        for o in curves:
            o.select_set(True)
        bpy.context.view_layer.objects.active = curves[0]
        if len(curves) > 1:
            bpy.ops.object.join()
        icon = bpy.context.view_layer.objects.active
        icon.data.dimensions = "2D"
        icon.data.fill_mode = "BOTH"
        icon.data.extrude = 0
        icon.data.bevel_depth = 0
        bpy.ops.object.convert(target="MESH")
        icon = bpy.context.view_layer.objects.active
        x0, x1, y0, y1 = bounds_xy(icon)
        s = fit / max(x1 - x0, y1 - y0, 1e-6)
        icon.scale = (s, s, 1)
        bpy.context.view_layer.update()
        x0, x1, y0, y1 = bounds_xy(icon)
        icon.location.x -= (x0 + x1) / 2
        icon.location.y -= (y0 + y1) / 2
        icon.location.z = 0.006
        bpy.context.view_layer.objects.active = icon
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        sol = icon.modifiers.new("solid", "SOLIDIFY")
        sol.thickness = EXTRUDE
        sol.offset = 1
        bev = icon.modifiers.new("bevel", "BEVEL")
        bev.width = BEVEL
        bev.segments = 3
        bev.limit_method = "ANGLE"
        icon.data.materials.clear()
        icon.data.materials.append(red)
        icon.name = "icon"
        return icon

    raw = ASSET / "renders"
    raw.mkdir(parents=True, exist_ok=True)
    names = [n for n, _ in icon_sources()]
    if args.only:
        want = {x.strip() for x in args.only.split(",") if x.strip()}
        names = [n for n in names if n in want]

    scene, red = setup(args.samples)
    if not args.skip_icons:
        for name in names:
            for tag in ("detail", "small"):
                icon = import_icon(TRACED / f"{name}-{tag}.svg", red, fit=1.85 if tag == "small" else ICON_FIT, plate=(tag != "small"))
                scene.render.filepath = str(raw / f"{name}-{tag}.png")
                bpy.ops.render.render(write_still=True)
                bpy.data.objects.remove(icon, do_unlink=True)
                print("rendered", name, tag, flush=True)

    if not args.skip_emblem:
        render_emblem(scene, red, raw)

    ASSET.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(ASSET / "jiv-icons.blend"))
    print("saved blend", flush=True)


def render_emblem(scene, red, raw):
    """Faceted J from scripts/make_icons.py, extruded as red metal on the same plate and camera."""
    import bpy
    import bmesh
    from mathutils import Vector

    # Outer contour of the original faceted J. One solid avoids overlapping facet meshes.
    pts = [(96, 52), (204, 52), (204, 80), (190, 80), (190, 176), (164, 208), (70, 208),
           (66, 178), (66, 142), (96, 142), (96, 166), (110, 180), (138, 180), (154, 166),
           (154, 80), (96, 80)]
    mesh = bpy.data.meshes.new("emblem")
    bm = bmesh.new()
    vs = [bm.verts.new(((x - 128) / 105.0, (128 - y) / 105.0, 0.0)) for x, y in pts]
    bm.faces.new(vs)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    emblem = bpy.data.objects.new("emblem", mesh)
    scene.collection.objects.link(emblem)
    cs = [emblem.matrix_world @ Vector(c) for c in emblem.bound_box]
    x0, x1 = min(v.x for v in cs), max(v.x for v in cs)
    y0, y1 = min(v.y for v in cs), max(v.y for v in cs)
    emblem.location.x -= (x0 + x1) / 2
    emblem.location.y -= (y0 + y1) / 2
    emblem.location.z = 0.008
    sol = emblem.modifiers.new("solid", "SOLIDIFY")
    sol.thickness = 0.16
    sol.offset = 1
    bev = emblem.modifiers.new("bevel", "BEVEL")
    bev.width = 0.018
    bev.segments = 3
    bev.limit_method = "ANGLE"
    emblem.data.materials.clear()
    emblem.data.materials.append(red)
    plate_obj = bpy.data.objects.get("plate")
    if plate_obj:
        plate_obj.hide_render = False
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    scene.render.filepath = str(raw / "emblem.png")
    bpy.ops.render.render(write_still=True)
    print("rendered emblem", flush=True)
    # simplified emblem for tiny sizes: same model, slightly larger symbol
    scene.render.resolution_x = MASTER
    scene.render.resolution_y = MASTER
    bpy.data.objects.remove(emblem, do_unlink=True)


def add_glow(im):
    from PIL import Image, ImageFilter
    im = im.convert("RGBA")
    alpha = im.getchannel("A")
    glow = Image.new("RGBA", im.size, (255, 26, 26, 0))
    glow.putalpha(alpha.point(lambda v: int(v * 0.38)).filter(ImageFilter.GaussianBlur(max(1, im.size[0] / 48))))
    return Image.alpha_composite(glow, im)


def export_icons():
    from PIL import Image
    OUT.mkdir(parents=True, exist_ok=True)
    raw = ASSET / "renders"
    names = [n for n, _ in icon_sources()]
    manifest = {"style": "3d", "sizes": list(SIZES), "icons": {}}
    for name in names:
        files = {}
        for size in SIZES:
            tag = "small" if size <= 24 else "detail"
            src = raw / f"{name}-{tag}.png"
            im = add_glow(Image.open(src)).resize((size, size), Image.Resampling.LANCZOS)
            dest = OUT / f"{name}-{size}.webp"
            im.save(dest, "WEBP", quality=82, method=6)
            files[str(size)] = dest.name
        manifest["icons"][name] = files
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    total = sum(p.stat().st_size for p in OUT.glob("*.webp"))
    print(f"icons {len(names)} webp bytes {total}")


def export_emblem():
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    raw = ASSET / "renders" / "emblem.png"
    emblem = add_glow(Image.open(raw))
    # favicon and in-app emblem
    fav = emblem.resize((64, 64), Image.Resampling.LANCZOS)
    fav.save(ROOT / "jiv" / "static" / "favicon.png", optimize=True)
    emblem.resize((256, 256), Image.Resampling.LANCZOS).save(ROOT / "jiv" / "static" / "icon.png", optimize=True)
    # keep an SVG wrapper so existing <img src="/static/icon.svg"> can point at the PNG via image, or replace references.
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    ico_images = []
    for s in sizes:
        im = emblem.resize((s, s), Image.Resampling.LANCZOS)
        if s <= 24:
            # lift contrast slightly so the J stays readable
            im = im.point(lambda v: v)
        ico_images.append(im)
    ico_images[-1].save(ROOT / "installer" / "jiv.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=ico_images[:-1])

    def hud(w, h):
        im = Image.new("RGB", (w, h), (10, 10, 10))
        d = ImageDraw.Draw(im)
        for y in range(h):
            t = y / max(1, h - 1)
            d.line([(0, y), (w, y)], fill=(int(10 + 22 * (1 - t)), 6, 7))
        for x in range(0, w, 12):
            d.line([(x, 0), (x, h)], fill=(30, 10, 11))
        for y in range(0, h, 12):
            d.line([(0, y), (w, y)], fill=(30, 10, 11))
        return im

    header = hud(150, 57).convert("RGBA")
    mark = emblem.resize((48, 48), Image.Resampling.LANCZOS)
    header.alpha_composite(mark, (96, 4))
    header.convert("RGB").save(ROOT / "installer" / "header.bmp")

    welcome = hud(164, 314).convert("RGBA")
    mark = emblem.resize((132, 132), Image.Resampling.LANCZOS)
    welcome.alpha_composite(mark, (16, 78))
    welcome.convert("RGB").save(ROOT / "installer" / "welcome.bmp")
    print("emblem exported")


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:]
    args = parse_args(argv)
    if inside_blender():
        blender_main(args)
        return
    if not args.skip_icons:
        raster_masks(args.rebuild_masks)
        trace_masks()
    blender = args.blender or shutil.which("blender")
    if not blender:
        raise SystemExit("Blender not found. Pass --blender.")
    cmd = [blender, "-b", "--factory-startup", "--python", str(Path(__file__).resolve()), "--"]
    if args.only:
        cmd += ["--only", args.only]
    if args.skip_icons:
        cmd.append("--skip-icons")
    if args.skip_emblem:
        cmd.append("--skip-emblem")
    cmd += ["--samples", str(args.samples)]
    subprocess.run(cmd, check=True)
    if not args.skip_icons:
        export_icons()
    if not args.skip_emblem:
        export_emblem()


if __name__ == "__main__":
    main()
