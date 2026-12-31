"""Export Jiv's faceted 3D J emblem + chamfered plate + techy red edge glow as a GLB.

Run with Blender:
  /workspace/jiv-3d-work/blender-4.2.3-linux-x64/blender -b --factory-startup --python scripts/export_emblem_glb.py
"""
from __future__ import annotations
import math
from pathlib import Path
import bpy
import bmesh
from mathutils import Vector

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "jiv" / "static" / "models" / "jiv-emblem.glb"
OUT.parent.mkdir(parents=True, exist_ok=True)

# Clean scene
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# Materials (PBR glTF-ready)
def make_mat(name, base_color, metallic=0.85, roughness=0.22, emission=None, emission_strength=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (*base_color, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    if emission is not None and "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (*emission, 1.0)
        bsdf.inputs["Emission Strength"].default_value = emission_strength
    return m

mat_red = make_mat("JivRedMetal", (0.265, 0.004, 0.007), metallic=0.62, roughness=0.26, emission=(0.195, 0.003, 0.005), emission_strength=0.45)
mat_plate = make_mat("JivPlateSteel", (0.14, 0.15, 0.17), metallic=0.78, roughness=0.34)
mat_glow = make_mat("JivEdgeGlow", (1.0, 0.12, 0.14), metallic=0.1, roughness=0.15, emission=(1.0, 0.12, 0.16), emission_strength=2.2)

def make_chamfer_plate(name, size, cut, depth, z_offset, mat):
    h = size / 2.0
    c = cut
    pts = [
        (-h + c, -h), (h - c, -h), (h, -h + c), (h, h - c),
        (h - c, h), (-h + c, h), (-h, h - c), (-h, -h + c),
    ]
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    vs = [bm.verts.new((x, y, 0.0)) for x, y in pts]
    bm.faces.new(vs)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.location.z = z_offset
    sol = obj.modifiers.new("solid", "SOLIDIFY")
    sol.thickness = depth
    sol.offset = -1
    bev = obj.modifiers.new("bevel", "BEVEL")
    bev.width = 0.04
    bev.segments = 2
    bev.limit_method = "ANGLE"
    obj.data.materials.append(mat)
    bpy.context.view_layer.objects.active = obj
    for mod in list(obj.modifiers):
        bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj

# 1. Chamfered octagonal plate
plate = make_chamfer_plate("JivPlate", size=2.10, cut=0.36, depth=0.22, z_offset=0.0, mat=mat_plate)

# 2. Techy emissive edge ring tucked cleanly around the plate perimeter
def make_edge_ring(name, outer_s, inner_s, cut, depth, z_offset, mat):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    def oct_pts(s, c):
        h = s / 2.0
        return [
            (-h + c, -h), (h - c, -h), (h, -h + c), (h, h - c),
            (h - c, h), (-h + c, h), (-h, h - c), (-h, -h + c),
        ]
    o_vs = [bm.verts.new((x, y, 0.0)) for x, y in oct_pts(outer_s, cut)]
    i_vs = [bm.verts.new((x, y, 0.0)) for x, y in oct_pts(inner_s, cut * (inner_s / outer_s))]
    n = len(o_vs)
    for k in range(n):
        k2 = (k + 1) % n
        bm.faces.new([o_vs[k], o_vs[k2], i_vs[k2], i_vs[k]])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.location.z = z_offset
    sol = obj.modifiers.new("solid", "SOLIDIFY")
    sol.thickness = depth
    sol.offset = 0
    obj.data.materials.append(mat)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier="solid")
    return obj

ring = make_edge_ring("JivEdgeRing", outer_s=2.18, inner_s=2.04, cut=0.38, depth=0.07, z_offset=-0.09, mat=mat_glow)

# 3. Faceted J emblem (exact contour from scripts/render_icons_3d.py)
pts = [
    (96, 52), (204, 52), (204, 80), (190, 80), (190, 176), (164, 208), (70, 208),
    (66, 178), (66, 142), (96, 142), (96, 166), (110, 180), (138, 180), (154, 166),
    (154, 80), (96, 80),
]
mesh = bpy.data.meshes.new("JivEmblemJ")
bm = bmesh.new()
vs = [bm.verts.new(((x - 128) / 100.0, (128 - y) / 100.0, 0.0)) for x, y in pts]
bm.faces.new(vs)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
bm.to_mesh(mesh)
bm.free()
emblem = bpy.data.objects.new("JivEmblemJ", mesh)
scene.collection.objects.link(emblem)
cs = [emblem.matrix_world @ Vector(c) for c in emblem.bound_box]
x0, x1 = min(v.x for v in cs), max(v.x for v in cs)
y0, y1 = min(v.y for v in cs), max(v.y for v in cs)
emblem.location.x -= (x0 + x1) / 2.0
emblem.location.y -= (y0 + y1) / 2.0
emblem.location.z = 0.015
sol = emblem.modifiers.new("solid", "SOLIDIFY")
sol.thickness = 0.22
sol.offset = 1
bev = emblem.modifiers.new("bevel", "BEVEL")
bev.width = 0.024
bev.segments = 2
bev.limit_method = "ANGLE"
emblem.data.materials.append(mat_red)
bpy.context.view_layer.objects.active = emblem
for mod in list(emblem.modifiers):
    bpy.ops.object.modifier_apply(modifier=mod.name)

# Center whole assembly around origin in Z
for obj in (plate, ring, emblem):
    obj.location.z -= 0.02

# Export compact binary glTF (.glb)
bpy.ops.export_scene.gltf(
    filepath=str(OUT),
    export_format="GLB",
    export_materials="EXPORT",
    export_yup=True,
    export_apply=True,
    export_texcoords=False,
    export_normals=True,
)
print("Exported GLB:", OUT, OUT.stat().st_size, "bytes")
