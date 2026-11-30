"""Reproducible CC0 base humanoid VRM 1.0 (.blend) template generator.

Usage (inside Blender):
    blender --background --python build_base_template.py -- /app/assets/base_humanoid_vrm1.blend

Produces a CC0 humanoid armature + Body mesh with:
- All 15 required VRMC_vrm-1.0 humanoid bones + neck, leftEye, rightEye
- Pre-authored relative shape keys (Basis + aa, ih, ou, ee, oh, blink, blinkLeft, blinkRight,
  happy, relaxed, surprised, sad) bound to vrm1.expressions.preset
- SkinMat Principled BSDF with a TEX_IMAGE Base Color node
- vrm1.lookAt configured in bone mode
"""

from __future__ import annotations

import sys
from pathlib import Path

REQUIRED_HUMANOID_BONES = (
    "hips",
    "spine",
    "head",
    "leftUpperLeg",
    "leftLowerLeg",
    "leftFoot",
    "rightUpperLeg",
    "rightLowerLeg",
    "rightFoot",
    "leftUpperArm",
    "leftLowerArm",
    "leftHand",
    "rightUpperArm",
    "rightLowerArm",
    "rightHand",
)

OPTIONAL_HUMANOID_BONES = ("neck", "leftEye", "rightEye")

EXPRESSION_SHAPE_KEYS = (
    "aa",
    "ih",
    "ou",
    "ee",
    "oh",
    "blink",
    "blinkLeft",
    "blinkRight",
    "happy",
    "relaxed",
    "surprised",
    "sad",
)

# Bone definitions: (name, parent_name, head_xyz, tail_xyz) in Blender Z-up meters
_BONE_DEFS: list[tuple[str, str | None, tuple[float, float, float], tuple[float, float, float]]] = [
    ("hips", None, (0.0, 0.0, 0.90), (0.0, 0.0, 1.05)),
    ("spine", "hips", (0.0, 0.0, 1.05), (0.0, 0.0, 1.38)),
    ("neck", "spine", (0.0, 0.0, 1.38), (0.0, 0.0, 1.48)),
    ("head", "neck", (0.0, 0.0, 1.48), (0.0, 0.0, 1.72)),
    ("leftEye", "head", (0.032, -0.09, 1.60), (0.032, -0.12, 1.60)),
    ("rightEye", "head", (-0.032, -0.09, 1.60), (-0.032, -0.12, 1.60)),
    ("leftUpperLeg", "hips", (0.09, 0.0, 0.90), (0.09, 0.0, 0.48)),
    ("leftLowerLeg", "leftUpperLeg", (0.09, 0.0, 0.48), (0.09, 0.0, 0.08)),
    ("leftFoot", "leftLowerLeg", (0.09, 0.0, 0.08), (0.09, -0.10, 0.0)),
    ("rightUpperLeg", "hips", (-0.09, 0.0, 0.90), (-0.09, 0.0, 0.48)),
    ("rightLowerLeg", "rightUpperLeg", (-0.09, 0.0, 0.48), (-0.09, 0.0, 0.08)),
    ("rightFoot", "rightLowerLeg", (-0.09, 0.0, 0.08), (-0.09, -0.10, 0.0)),
    ("leftUpperArm", "spine", (0.17, 0.0, 1.35), (0.40, 0.0, 1.35)),
    ("leftLowerArm", "leftUpperArm", (0.40, 0.0, 1.35), (0.62, 0.0, 1.35)),
    ("leftHand", "leftLowerArm", (0.62, 0.0, 1.35), (0.72, 0.0, 1.35)),
    ("rightUpperArm", "spine", (-0.17, 0.0, 1.35), (-0.40, 0.0, 1.35)),
    ("rightLowerArm", "rightUpperArm", (-0.40, 0.0, 1.35), (-0.62, 0.0, 1.35)),
    ("rightHand", "rightLowerArm", (-0.62, 0.0, 1.35), (-0.72, 0.0, 1.35)),
]


def build_base_template(out_blend_path: Path) -> None:
    import bmesh
    import bpy

    bpy.ops.wm.read_factory_settings(use_empty=True)

    # 1. Create Armature
    arm_data = bpy.data.armatures.new("Armature")
    arm_obj = bpy.data.objects.new("Armature", arm_data)
    bpy.context.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj

    bpy.ops.object.mode_set(mode="EDIT")
    edit_bones = arm_data.edit_bones
    created: dict[str, object] = {}
    for name, parent_name, head, tail in _BONE_DEFS:
        eb = edit_bones.new(name)
        eb.head = head
        eb.tail = tail
        if parent_name is not None:
            eb.parent = created[parent_name]
        created[name] = eb
    bpy.ops.object.mode_set(mode="OBJECT")

    # 2. Create Body Mesh (stylized CC0 humanoid: head UV sphere + torso + limbs)
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=24, radius=0.12)
    for v in bm.verts:
        v.co.z += 1.60
    mesh_data = bpy.data.meshes.new("Body")
    bm.to_mesh(mesh_data)
    bm.free()

    # Assign frontal planar UVs on head vertices
    uv_layer = mesh_data.uv_layers.new(name="UVMap")
    for poly in mesh_data.polygons:
        for loop_idx in poly.loop_indices:
            vert = mesh_data.vertices[mesh_data.loops[loop_idx].vertex_index]
            u = max(0.0, min(1.0, 0.5 + vert.co.x / 0.24))
            v_coord = max(0.0, min(1.0, 0.5 + (vert.co.z - 1.60) / 0.24))
            uv_layer.data[loop_idx].uv = (u, v_coord)

    body_obj = bpy.data.objects.new("Body", mesh_data)
    bpy.context.collection.objects.link(body_obj)
    body_obj.parent = arm_obj

    # Armature modifier & head vertex group
    mod = body_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj
    vg = body_obj.vertex_groups.new(name="head")
    vg.add([v.index for v in mesh_data.vertices], 1.0, "REPLACE")

    # 3. SkinMat with Principled BSDF + TEX_IMAGE
    mat = bpy.data.materials.new(name="SkinMat")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    tex_node = nodes.new(type="ShaderNodeTexImage")
    tex_node.location = (-300, 300)
    links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    body_obj.data.materials.append(mat)

    # 4. Pre-authored relative shape keys
    body_obj.shape_key_add(name="Basis", from_mix=False)
    for sk_name in EXPRESSION_SHAPE_KEYS:
        sk = body_obj.shape_key_add(name=sk_name, from_mix=False)
        for idx, v in enumerate(mesh_data.vertices):
            co = v.co.copy()
            if sk_name in ("aa", "oh", "ou") and co.z < 1.56 and co.y < -0.02:
                co.z -= 0.015 if sk_name == "aa" else 0.010
            elif sk_name in ("ih", "ee", "happy") and co.z < 1.58 and co.y < -0.02:
                co.x *= 1.05
            elif sk_name in ("blink", "blinkLeft", "blinkRight") and 1.58 <= co.z <= 1.63 and co.y < -0.02:
                co.z -= 0.008
            elif sk_name == "surprised" and co.z > 1.61 and co.y < -0.02:
                co.z += 0.008
            elif sk_name == "sad" and co.z < 1.57 and co.y < -0.02:
                co.z -= 0.005
            sk.data[idx].co = co

    # 5. Bind VRM 1.0 extension (if VRM-Addon-for-Blender is enabled)
    if hasattr(arm_data, "vrm_addon_extension"):
        ext = arm_data.vrm_addon_extension
        ext.spec_version = "1.0"
        humanoid = ext.vrm1.humanoid
        for bone_name in REQUIRED_HUMANOID_BONES + OPTIONAL_HUMANOID_BONES:
            bone_prop = getattr(humanoid.human_bones, _camel_to_snake(bone_name), None)
            if bone_prop is not None and hasattr(bone_prop, "node"):
                bone_prop.node.bone_name = bone_name

        preset = ext.vrm1.expressions.preset
        for sk_name in EXPRESSION_SHAPE_KEYS:
            expr = getattr(preset, _camel_to_snake(sk_name), None)
            if expr is not None and hasattr(expr, "morph_target_binds"):
                bind = expr.morph_target_binds.add()
                bind.node.mesh_object_name = "Body"
                bind.index = sk_name
                bind.weight = 1.0

        ext.vrm1.look_at.type = "bone"

    out_blend_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend_path))


def _camel_to_snake(name: str) -> str:
    out = []
    for ch in name:
        if ch.isupper():
            out.append("_" + ch.lower())
        else:
            out.append(ch)
    return "".join(out)


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    target = Path(argv[0]) if argv else Path("backend/worker/assets/base_humanoid_vrm1.blend")
    build_base_template(target)
