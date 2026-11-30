# Photo → `.vrm` (VRM 1.0) Conversion — Primary-Source Technical Research

**Date:** 2026-11-27  
**Scope:** Evaluating open-source, commercial-safe pipelines to automatically convert a user-uploaded photo into a rigged, lip-sync-ready `.vrm` (`VRMC_vrm-1.0`) 3D avatar for Personal AI World.  
**Codebase Context:** `backend/worker/worker/jobs/avatar.py` (`AvatarReconstructHandler`), `backend/api/app/modules/avatar/router.py`, `frontend/src/controllers/AvatarController.ts` (`VrmAvatarDriver`).

---

## Executive Summary

1. **Generic Single-Image 3D Generators (`TRELLIS`, `Hunyuan3D-2`, `CharacterGen`, `UniRig`) Cannot Lip-Sync Out of the Box:** They output static meshes or body-only skeletons without topology-consistent facial morph targets (`aa`, `ih`, `ou`, `ee`, `oh`, `blink`) or separated eyelids/teeth/eyeballs.
2. **Ready Player Me Is Discontinued:** Acquired by Netflix in Dec 2025; public avatar creator and developer APIs shut down on **January 31, 2026**. (Avaturn Pro starts at ~$800/mo.)
3. **Recommended Open-Source Commercial-Safe Path (Photo → `.vrm`):**
   - **Parametric Head Fit + UV Texture Projection + Headless Blender `.vrm` Export:**
     - Fit **MediaPipe Face Landmarker (`Apache-2.0`)** 478 3D landmarks + **FLAME 2023 Open (`CC-BY-4.0`)** (or RBF/TPS warp—**never** NC `DECA`/`EMOCA`/`SMIRK` weights) to match the user's facial proportions.
     - Project the frontal portrait onto a clean UV atlas + inpaint occluded skin/hair regions.
     - Apply vertex offsets to the `Basis` shape key and swap the albedo texture on an offline-authored **`CC0` VRM 1.0 `.blend` template** inside **headless Blender** using **`saturday06/VRM-Addon-for-Blender` (`MIT`)**, exporting a valid `avatar.vrm`.

---

## 1. VRM 1.0 (`VRMC_vrm-1.0`) Requirements & Compatibility

- **Official Spec:** [`vrm-c/vrm-specification` (`VRMC_vrm-1.0`)](https://github.com/vrm-c/vrm-specification/tree/master/specification/VRMC_vrm-1.0)
- **15 Required Humanoid Bones (`humanoid.md`):**
  - Torso/Head: `hips`, `spine`, `head` (`chest`, `upperChest`, `neck`, `jaw`, `leftEye`, `rightEye` optional)
  - Legs: `leftUpperLeg`, `leftLowerLeg`, `leftFoot`, `rightUpperLeg`, `rightLowerLeg`, `rightFoot`
  - Arms: `leftUpperArm`, `leftLowerArm`, `leftHand`, `rightUpperArm`, `rightLowerArm`, `rightHand`
- **Expressions (`expressions.md`):** Driven in `[0.0, 1.0]` via `morphTargetBinds`:
  - Lip-sync visemes: `aa`, `ih`, `ou`, `ee`, `oh`
  - Blink: `blink`, `blinkLeft`, `blinkRight`
  - Emotions: `neutral`, `happy`, `angry`, `sad`, `relaxed`, `surprised`
  - Gaze: `lookUp`, `lookDown`, `lookLeft`, `lookRight` (or `lookAtType = "bone"` rotating `leftEye`/`rightEye`)
- **Frontend Alignment:** Matches `VrmAvatarDriver`, `LipSyncController`, and `FacialController` in `frontend/src/controllers/` (`@pixiv/three-vrm`).

---

## 2. Headless `.vrm` Export in Docker (`VRM-Addon-for-Blender`)

- **Repository:** [`saturday06/VRM-Addon-for-Blender`](https://github.com/saturday06/VRM-Addon-for-Blender)
- **License:** Dual-licensed **`MIT OR GPL-3.0-or-later`** (commercial-safe under `MIT`).
- **Headless Execution:** Runs via `blender --background template.blend --python bake_vrm.py -- <args>` in Linux Docker containers (install `libxi6`, `libgl1-mesa-glx`, `libsm6`, `libxrender1`, `libfontconfig1`; wrap with `xvfb-run -a` if any baking step touches OpenGL).

```python
import sys
import bpy

argv = sys.argv[sys.argv.index("--") + 1 :]
texture_path, out_vrm_path = argv[0], argv[1]

armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
body_mesh = bpy.data.objects["Body"]

# 1. Swap Base Color image on the head/skin material
img = bpy.data.images.load(texture_path)
mat = body_mesh.data.materials["SkinMat"]
bsdf_tex = next(n for n in mat.node_tree.nodes if n.type == "TEX_IMAGE")
bsdf_tex.image = img

# 2. Apply fitted head vertex deltas to Basis (relative shape keys ride on top automatically)

# 3. Export VRM 1.0
armature.data.vrm_addon_extension.spec_version = "1.0"
bpy.ops.object.select_all(action="DESELECT")
armature.select_set(True)
bpy.context.view_layer.objects.active = armature

res = bpy.ops.export_scene.vrm(filepath=out_vrm_path)
if res != {"FINISHED"}:
    raise RuntimeError(f"VRM export failed: {res}")
```

---

## 3. Comparison of Photo → 3D Rigged Avatar Approaches

| Approach / Project | Primary Source | License (Code / Weights) | Rigged Humanoid? | Lip-Sync Blendshapes (`aa/ih/ou/ee/oh`)? | Verdict |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Template + FLAME 2023 / RBF + Blender `VRM-Addon`** | [`VRM-Addon-for-Blender`](https://github.com/saturday06/VRM-Addon-for-Blender), [FLAME 2023 Open](https://flame.is.tue.mpg.de/) | `MIT` + `CC-BY-4.0` + `CC0` template | **Yes (VRM 1.0)** | **Yes (pre-authored)** | **Recommended for Track A** |
| **MPFB2 (MakeHuman)** | [`makehumancommunity/mpfb2`](https://github.com/makehumancommunity/mpfb2) | Code: `GPL-3.0` (MakeHuman `AGPL-3.0`); **Exported assets: `CC0 1.0`** | Yes | Authorable | Use **offline** to build the `CC0` `.blend` template; keep GPL/AGPL code out of runtime worker |
| **TRELLIS** | [`microsoft/TRELLIS`](https://github.com/microsoft/TRELLIS) | `MIT` | No | **No** | Static room props only |
| **UniRig** | [`VAST-AI-Research/UniRig`](https://github.com/VAST-AI-Research/UniRig) | `MIT` | Skeleton only | **No** | No facial visemes |
| **CharacterGen** | [`zjp-shadow/CharacterGen`](https://github.com/zjp-shadow/CharacterGen) | `Apache-2.0` code / NC dataset caveats | No | **No** | Static mesh only |
| **Hunyuan3D-2** | [`Tencent-Hunyuan/Hunyuan3D-2`](https://github.com/Tencent-Hunyuan/Hunyuan3D-2) | Community (<1M MAU) | No | **No** | Static mesh only |
| **Ready Player Me** | — | Shut down Jan 31, 2026 | — | — | Discontinued |
| **Avaturn** | [avaturn.me](https://avaturn.me) | Commercial SaaS (~$800/mo+) | Yes (GLB) | Yes | Paid SaaS fallback |

---

## 4. End-to-End Integration into Personal AI World

1. **Worker (`backend/worker/worker/jobs/avatar.py`):**
   - Extend `AvatarReconstructHandler` (`job_type = "avatar.reconstruct"`) with `mode = "vrm_3d"`.
   - Verify `visual_likeness` consent + `media_assets.status == 'validated'`.
   - Run MediaPipe (`Apache-2.0`) landmark extraction → head vertex delta fit + UV texture projection/inpainting → headless Blender `bake_vrm.py` → upload `avatar.vrm` to MinIO (`workspaces/{ws}/agents/{agent}/avatar/vrm/{version}/avatar.vrm`) → insert `avatar_versions` (`format='vrm'`, `status='ready'`).
2. **API (`backend/api/app/modules/avatar/router.py`):**
   - `POST /v1/workspaces/{ws}/agents/{agent}/avatar/build` enqueues `avatar.reconstruct` (`mode="vrm_3d"`).
   - `GET /v1/workspaces/{ws}/agents/{agent}/avatar/manifest` queries latest `ready` `avatar_versions` row and returns a short-lived MinIO presigned GET URL (`avatar_url`, `format: "vrm"`).
3. **Frontend (`frontend/src/App.tsx` & `WorldCanvas.tsx`):**
   - Fetch `GET .../avatar/manifest` when an agent is selected and pass `manifest.avatar_url` into `avatarUrl`, automatically replacing the blue placeholder sphere with the user's rigged `.vrm` avatar.
