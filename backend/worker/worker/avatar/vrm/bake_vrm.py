"""Headless Blender VRM 1.0 baker + Python-only DeterministicStubVrmBuilder."""

from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Protocol

import numpy as np

from worker.avatar.vrm.build_base_template import EXPRESSION_SHAPE_KEYS, REQUIRED_HUMANOID_BONES

OPTIONAL_HUMANOID_BONES = ("neck", "leftEye", "rightEye")
ALL_HUMANOID_BONES = REQUIRED_HUMANOID_BONES + OPTIONAL_HUMANOID_BONES


class VrmBuilderProtocol(Protocol):
    """Protocol for building a VRM 1.0 (.vrm) file from UV albedo and facial deltas."""

    def build(self, albedo_path: Path, deltas_path: Path, out_vrm_path: Path) -> Path:
        """Build a VRM 1.0 binary at out_vrm_path and return its path."""
        ...


class BlenderVrmBuilder:
    """Invokes headless Blender with VRM-Addon-for-Blender (MIT) to bake avatar.vrm."""

    def __init__(
        self,
        blender_bin: str = "blender",
        base_blend_path: Path = Path("/app/assets/base_humanoid_vrm1.blend"),
        bake_script_path: Path | None = None,
    ) -> None:
        self._blender_bin = blender_bin
        self._base_blend_path = Path(base_blend_path)
        self._bake_script_path = bake_script_path or Path(__file__).resolve()

    def build(self, albedo_path: Path, deltas_path: Path, out_vrm_path: Path) -> Path:
        if shutil.which(self._blender_bin) is None:
            raise FileNotFoundError(
                f"Blender binary '{self._blender_bin}' not found. "
                "Set VRM_BUILDER_BACKEND=stub or install Blender."
            )
        if not self._base_blend_path.exists():
            raise FileNotFoundError(f"Base template .blend not found: {self._base_blend_path}")

        out_vrm_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self._blender_bin,
            "--background",
            str(self._base_blend_path),
            "--python",
            str(self._bake_script_path),
            "--",
            str(albedo_path),
            str(deltas_path),
            str(out_vrm_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not out_vrm_path.exists():
            raise RuntimeError(
                f"Blender VRM bake failed (code={res.returncode}): {res.stderr[-1000:]}"
            )
        return out_vrm_path


class DeterministicStubVrmBuilder:
    """Pure-Python VRM 1.0 (.vrm) binary builder for CPU/CI without Blender.

    Emits a valid glTF 2.0 binary (.glb) containing:
    - VRMC_vrm 1.0 extension with all 15 required humanoid bones + neck/eyes
    - Pre-authored expression morph targets (aa, ih, ou, ee, oh, blink, blinkLeft,
      blinkRight, happy, relaxed, surprised, sad, neutral)
    - Embedded albedo.png texture mapped onto a skinned humanoid head/body mesh
    - Facial proportion deltas applied to head vertices
    """

    def build(self, albedo_path: Path, deltas_path: Path, out_vrm_path: Path) -> Path:
        deltas = json.loads(deltas_path.read_text(encoding="utf-8"))
        albedo_bytes = albedo_path.read_bytes()

        positions, normals, uvs, joints, weights, indices, morph_deltas = _build_humanoid_geometry(
            deltas
        )

        bin_parts: list[bytes] = []
        buffer_views: list[dict[str, object]] = []
        accessors: list[dict[str, object]] = []

        def append_view(data: bytes, target: int | None = None) -> int:
            offset = sum(len(p) for p in bin_parts)
            pad = (-len(data)) % 4
            bin_parts.append(data + (b"\x00" * pad))
            bv: dict[str, object] = {
                "buffer": 0,
                "byteOffset": offset,
                "byteLength": len(data),
            }
            if target is not None:
                bv["target"] = target
            buffer_views.append(bv)
            return len(buffer_views) - 1

        def add_accessor(
            bv_idx: int,
            comp_type: int,
            count: int,
            acc_type: str,
            min_vals: list[float] | None = None,
            max_vals: list[float] | None = None,
        ) -> int:
            acc: dict[str, object] = {
                "bufferView": bv_idx,
                "componentType": comp_type,
                "count": count,
                "type": acc_type,
            }
            if min_vals is not None and max_vals is not None:
                acc["min"] = min_vals
                acc["max"] = max_vals
            accessors.append(acc)
            return len(accessors) - 1

        pos_bv = append_view(positions.tobytes(), target=34962)
        pos_acc = add_accessor(
            pos_bv,
            5126,
            len(positions),
            "VEC3",
            positions.min(axis=0).tolist(),
            positions.max(axis=0).tolist(),
        )

        norm_bv = append_view(normals.tobytes(), target=34962)
        norm_acc = add_accessor(norm_bv, 5126, len(normals), "VEC3")

        uv_bv = append_view(uvs.tobytes(), target=34962)
        uv_acc = add_accessor(uv_bv, 5126, len(uvs), "VEC2")

        jnt_bv = append_view(joints.tobytes(), target=34962)
        jnt_acc = add_accessor(jnt_bv, 5123, len(joints), "VEC4")

        wgt_bv = append_view(weights.tobytes(), target=34962)
        wgt_acc = add_accessor(wgt_bv, 5126, len(weights), "VEC4")

        idx_bv = append_view(indices.tobytes(), target=34963)
        idx_acc = add_accessor(idx_bv, 5125, len(indices), "SCALAR")

        targets: list[dict[str, int]] = []
        for delta_arr in morph_deltas:
            m_bv = append_view(delta_arr.tobytes(), target=34962)
            m_acc = add_accessor(
                m_bv,
                5126,
                len(delta_arr),
                "VEC3",
                delta_arr.min(axis=0).tolist(),
                delta_arr.max(axis=0).tolist(),
            )
            targets.append({"POSITION": m_acc})

        # Inverse bind matrices (18 identity 4x4 float32 matrices)
        ibm = np.broadcast_to(np.eye(4, dtype=np.float32), (len(ALL_HUMANOID_BONES), 4, 4)).copy()
        ibm_bv = append_view(ibm.tobytes())
        ibm_acc = add_accessor(ibm_bv, 5126, len(ALL_HUMANOID_BONES), "MAT4")

        img_bv = append_view(albedo_bytes)

        nodes = _build_bone_nodes()
        mesh_node_idx = len(nodes)
        nodes.append({"name": "Body", "mesh": 0, "skin": 0})

        human_bones = {name: {"node": idx} for idx, name in enumerate(ALL_HUMANOID_BONES)}
        preset_expressions: dict[str, object] = {
            "neutral": {"isBinary": False, "morphTargetBinds": []},
        }
        for target_idx, expr_name in enumerate(EXPRESSION_SHAPE_KEYS):
            preset_expressions[expr_name] = {
                "isBinary": False,
                "morphTargetBinds": [
                    {"node": mesh_node_idx, "index": target_idx, "weight": 1.0}
                ],
            }

        bin_bytes = b"".join(bin_parts)
        gltf_json = {
            "asset": {"version": "2.0", "generator": "PAW-DeterministicStubVrmBuilder-1.0"},
            "extensionsUsed": ["VRMC_vrm"],
            "scene": 0,
            "scenes": [{"nodes": [0, mesh_node_idx]}],
            "nodes": nodes,
            "skins": [
                {
                    "inverseBindMatrices": ibm_acc,
                    "joints": list(range(len(ALL_HUMANOID_BONES))),
                    "skeleton": 0,
                }
            ],
            "meshes": [
                {
                    "name": "Body",
                    "primitives": [
                        {
                            "attributes": {
                                "POSITION": pos_acc,
                                "NORMAL": norm_acc,
                                "TEXCOORD_0": uv_acc,
                                "JOINTS_0": jnt_acc,
                                "WEIGHTS_0": wgt_acc,
                            },
                            "indices": idx_acc,
                            "material": 0,
                            "targets": targets,
                        }
                    ],
                    "extras": {"targetNames": list(EXPRESSION_SHAPE_KEYS)},
                }
            ],
            "materials": [
                {
                    "name": "SkinMat",
                    "pbrMetallicRoughness": {
                        "baseColorTexture": {"index": 0},
                        "metallicFactor": 0.0,
                        "roughnessFactor": 0.75,
                    },
                }
            ],
            "textures": [{"sampler": 0, "source": 0}],
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}],
            "images": [{"bufferView": img_bv, "mimeType": "image/png", "name": "albedo"}],
            "accessors": accessors,
            "bufferViews": buffer_views,
            "buffers": [{"byteLength": len(bin_bytes)}],
            "extensions": {
                "VRMC_vrm": {
                    "specVersion": "1.0",
                    "meta": {
                        "name": "PAW Avatar",
                        "version": "1.0",
                        "authors": ["Personal AI World"],
                        "licenseUrl": "https://vrm.dev/licenses/1.0/",
                        "avatarPermission": "onlyAuthor",
                        "commercialUsage": "personalNonProfit",
                        "creditNotation": "required",
                        "allowExcessivelyViolentUsage": False,
                        "allowExcessivelySexualUsage": False,
                        "allowPoliticalOrReligiousUsage": False,
                        "allowAntisocialOrHateUsage": False,
                        "modification": "prohibited",
                    },
                    "humanoid": {"humanBones": human_bones},
                    "expressions": {"preset": preset_expressions},
                    "lookAt": {
                        "offsetFromHeadBone": [0.0, 0.06, 0.0],
                        "type": "bone",
                        "rangeMapHorizontalInner": {"inputMaxValue": 90.0, "outputScale": 10.0},
                        "rangeMapHorizontalOuter": {"inputMaxValue": 90.0, "outputScale": 10.0},
                        "rangeMapVerticalDown": {"inputMaxValue": 90.0, "outputScale": 10.0},
                        "rangeMapVerticalUp": {"inputMaxValue": 90.0, "outputScale": 10.0},
                    },
                }
            },
        }

        json_raw = json.dumps(gltf_json, separators=(",", ":")).encode("utf-8")
        json_pad = (-len(json_raw)) % 4
        json_bytes = json_raw + (b" " * json_pad)

        total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
        header = struct.pack("<III", 0x46546C67, 2, total_len)
        json_chunk = struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
        bin_chunk = struct.pack("<II", len(bin_bytes), 0x004E4942) + bin_bytes

        out_vrm_path.parent.mkdir(parents=True, exist_ok=True)
        out_vrm_path.write_bytes(header + json_chunk + bin_chunk)
        return out_vrm_path


def create_vrm_builder(
    backend: str = "stub",
    blender_bin: str = "blender",
    base_blend_path: str | Path = "/app/assets/base_humanoid_vrm1.blend",
) -> VrmBuilderProtocol:
    """Factory for VRM builder backend ('stub' or 'blender')."""
    if backend == "blender":
        return BlenderVrmBuilder(blender_bin=blender_bin, base_blend_path=Path(base_blend_path))
    return DeterministicStubVrmBuilder()


def _build_bone_nodes() -> list[dict[str, object]]:
    # Index map matching ALL_HUMANOID_BONES (0..17)
    idx_by_name = {name: i for i, name in enumerate(ALL_HUMANOID_BONES)}
    # Local translations in Y-up glTF space
    translations: dict[str, list[float]] = {
        "hips": [0.0, 0.90, 0.0],
        "spine": [0.0, 0.15, 0.0],
        "neck": [0.0, 0.33, 0.0],
        "head": [0.0, 0.10, 0.0],
        "leftEye": [0.032, 0.12, 0.09],
        "rightEye": [-0.032, 0.12, 0.09],
        "leftUpperLeg": [0.09, 0.0, 0.0],
        "leftLowerLeg": [0.0, -0.42, 0.0],
        "leftFoot": [0.0, -0.40, 0.0],
        "rightUpperLeg": [-0.09, 0.0, 0.0],
        "rightLowerLeg": [0.0, -0.42, 0.0],
        "rightFoot": [0.0, -0.40, 0.0],
        "leftUpperArm": [0.17, 0.30, 0.0],
        "leftLowerArm": [0.23, 0.0, 0.0],
        "leftHand": [0.22, 0.0, 0.0],
        "rightUpperArm": [-0.17, 0.30, 0.0],
        "rightLowerArm": [-0.23, 0.0, 0.0],
        "rightHand": [-0.22, 0.0, 0.0],
    }
    children_map: dict[str, list[str]] = {
        "hips": ["spine", "leftUpperLeg", "rightUpperLeg"],
        "spine": ["neck", "leftUpperArm", "rightUpperArm"],
        "neck": ["head"],
        "head": ["leftEye", "rightEye"],
        "leftUpperLeg": ["leftLowerLeg"],
        "leftLowerLeg": ["leftFoot"],
        "rightUpperLeg": ["rightLowerLeg"],
        "rightLowerLeg": ["rightFoot"],
        "leftUpperArm": ["leftLowerArm"],
        "leftLowerArm": ["leftHand"],
        "rightUpperArm": ["rightLowerArm"],
        "rightLowerArm": ["rightHand"],
    }
    nodes: list[dict[str, object]] = []
    for name in ALL_HUMANOID_BONES:
        node: dict[str, object] = {"name": name, "translation": translations[name]}
        kids = children_map.get(name)
        if kids:
            node["children"] = [idx_by_name[k] for k in kids]
        nodes.append(node)
    return nodes


def _build_humanoid_geometry(
    deltas: dict[str, float],
) -> tuple[
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    np.ndarray,
    list[np.ndarray],
]:
    """Generate a UV-mapped head + torso mesh in Y-up glTF coordinates with 12 morph targets."""
    u_seg, v_seg = 24, 16
    jaw_scale = 1.0 + float(deltas.get("jaw_width", 0.0))
    nose_scale = 1.0 + float(deltas.get("nose_length", 0.0))

    pos_list: list[list[float]] = []
    norm_list: list[list[float]] = []
    uv_list: list[list[float]] = []
    idx_list: list[int] = []

    head_cy = 1.60
    rx, ry, rz = 0.11 * jaw_scale, 0.135 * nose_scale, 0.12
    for iv in range(v_seg + 1):
        phi = math.pi * iv / v_seg
        for iu in range(u_seg + 1):
            theta = 2.0 * math.pi * iu / u_seg
            nx = math.sin(phi) * math.sin(theta)
            ny = math.cos(phi)
            nz = math.sin(phi) * math.cos(theta)
            pos_list.append([rx * nx, head_cy + ry * ny, rz * nz])
            n_len = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            norm_list.append([nx / n_len, ny / n_len, nz / n_len])
            # Frontal face (+Z) maps cleanly to central UV atlas [0.22..0.78]
            u = 0.5 + 0.28 * nx
            v = 0.5 - 0.28 * ny
            uv_list.append([float(np.clip(u, 0.0, 1.0)), float(np.clip(v, 0.0, 1.0))])

    stride = u_seg + 1
    for iv in range(v_seg):
        for iu in range(u_seg):
            a = iv * stride + iu
            b = a + stride
            idx_list.extend([a, b, a + 1, b, b + 1, a + 1])

    positions = np.array(pos_list, dtype=np.float32)
    normals = np.array(norm_list, dtype=np.float32)
    uvs = np.array(uv_list, dtype=np.float32)
    indices = np.array(idx_list, dtype=np.uint32)

    n_verts = len(positions)
    joints = np.zeros((n_verts, 4), dtype=np.uint16)
    joints[:, 0] = ALL_HUMANOID_BONES.index("head")
    weights = np.zeros((n_verts, 4), dtype=np.float32)
    weights[:, 0] = 1.0

    morph_deltas: list[np.ndarray] = []
    for expr in EXPRESSION_SHAPE_KEYS:
        d = np.zeros_like(positions)
        front = positions[:, 2] > 0.02
        lower_face = (positions[:, 1] < head_cy - 0.02) & front
        eye_band = (np.abs(positions[:, 1] - (head_cy + 0.015)) < 0.025) & front
        if expr in ("aa", "oh", "ou"):
            d[lower_face, 1] = -0.018 if expr == "aa" else -0.011
        elif expr in ("ih", "ee", "happy"):
            d[lower_face, 0] = np.sign(positions[lower_face, 0]) * 0.008
        elif expr in ("blink", "blinkLeft", "blinkRight"):
            d[eye_band, 1] = -0.008
        elif expr == "surprised":
            d[eye_band, 1] = 0.008
        elif expr == "sad":
            d[lower_face, 1] = -0.005
        elif expr == "relaxed":
            d[lower_face, 1] = 0.003
        morph_deltas.append(d)

    return positions, normals, uvs, joints, weights, indices, morph_deltas


def _run_blender_bake_main() -> None:
    import bpy

    argv = sys.argv[sys.argv.index("--") + 1 :]
    albedo_path, deltas_path, out_vrm_path = argv[0], argv[1], argv[2]
    deltas = json.loads(Path(deltas_path).read_text(encoding="utf-8"))

    armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
    body_mesh = bpy.data.objects["Body"]

    img = bpy.data.images.load(albedo_path)
    mat = body_mesh.data.materials["SkinMat"]
    bsdf_tex = next(n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE")
    bsdf_tex.image = img

    # Apply facial proportion deltas to Basis shape key
    basis = body_mesh.data.shape_keys.key_blocks["Basis"]
    jaw_scale = 1.0 + float(deltas.get("jaw_width", 0.0))
    nose_scale = 1.0 + float(deltas.get("nose_length", 0.0))
    for pt in basis.data:
        pt.co.x *= jaw_scale
        pt.co.z = 1.60 + (pt.co.z - 1.60) * nose_scale

    armature.data.vrm_addon_extension.spec_version = "1.0"
    bpy.ops.object.select_all(action="DESELECT")
    armature.select_set(True)
    bpy.context.view_layer.objects.active = armature

    res = bpy.ops.export_scene.vrm(filepath=out_vrm_path)
    if res != {"FINISHED"}:
        raise RuntimeError(f"VRM export failed: {res}")


if __name__ == "__main__":
    _run_blender_bake_main()
