# Research: Top-to-Bottom Upgrade for Photorealistic Multi-View VRM Avatars

This document audits the current photo-to-avatar and rendering pipeline in `vrm-avatar-maker` and synthesizes primary-source research papers, graphics specifications, and open-source implementations to chart a path toward **AAA / GTA VI–style** realism within the browser and VRM 1.0 constraints (≤ 40,000 triangles, ≤ 16 materials, ≤ 2048 px textures, ≤ 20 MB).

---

## 1. Diagnosis of the Current Pipeline

Based on an audit of [web/lib/photo-fit.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/photo-fit.js), [web/editor/editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js), [web/lib/vrm-export.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/vrm-export.js), and [pipeline/modifiers.json](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/pipeline/modifiers.json), the flat/uncanny look and face-fitting failures stem from five root causes:

### 1.1 2D-Only Landmark Fitting & Perspective Mismatch
- **Zeroed depth (`z`)**: `photoWeights` ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L790)) sets `wt[k] = 0` for all `z` coordinates, and `alignFlat` ([photo-fit.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/photo-fit.js#L99-L115)) only solves a 2D similarity transform (scale, in-plane rotation, translation).
- **FOV mismatch**: `faceCamera` ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L735-L748)) renders the avatar at a fixed `20°` vertical FOV from `1 m` away (~140 mm telephoto), whereas real webcams and phone selfies use `50°–70°` FOV at `0.4–0.6 m`. Perspective foreshortening (larger nose, narrower jaw/ears) gets baked directly into `noseSize` and `headWidth` morphs.
- **Coarse pose search**: `findAngle` ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L794-L815)) searches discrete `(yaw, pitch)` steps down to `0.05 rad` (~2.9°) with no roll or focal-length estimation.

### 1.2 Low Geometric Expressiveness & Regularization Bias
- Only **15** MakeHuman face sliders (`FIT_FACE`, [editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L719-L720)) and **2** ancestry weights (`african`, `asian`) are solved. Key identity features—brow ridge/shape, eye spacing/tilt/eyelid fold, nose bridge width, philtrum length, lip corners, jaw angle, and ears—are not fitted.
- `gender` and `age` remain locked to UI defaults, biasing bone structure and `photo-bias.json` interpolation (which is a single static offset calibrated on 28 NASA portraits at age 40).
- Tikhonov regularization (`λ = 0.08`, [editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L872)) pulls all sliders toward `0`, pushing every output toward the generic MakeHuman average face.

### 1.3 No Facial Texture Projection
- Skin is generated solely by cross-fading two generic MakeHuman textures (`{bucket}_caucasian_{gender}` and `{bucket}_african_{gender}`) with a `soft-light` tint ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L463-L511)). No facial albedo, pores, freckles, eyebrows, lip color, or subtle asymmetry are transferred from the user's photos.

### 1.4 Fragile Color, Hair, and Feature Sampling
- **Skin tone**: Mapped linearly from CIELAB `L* ∈ [54, 73]` ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js#L883-L886)) without white-balance or exposure normalization; bright lighting or dark skin clamps to extremes.
- **Hair**: `findHair` ([photo-fit.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/photo-fit.js#L53-L73)) only checks forehead coverage (`cover < 0.12` = bald) and median RGB; it cannot classify hair length, curl, parting, or style.
- **Eyes & facial hair**: Irises are quantized to 9 presets (`EYE_IRIS`); eyebrows, stubble, and beards are not detected from the photo at all.

### 1.5 Flat PBR Materials & Scene Lighting
- **No micro-detail maps**: Neither the editor nor `writeVRM` ([vrm-export.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/vrm-export.js#L220-L228)) uses normal maps, roughness maps, AO maps, or subsurface scattering. Every mesh uses a flat scalar `roughness` (`0.7` body, `0.8` clothes/hair/eyes, `0.5` teeth).
- **Flat lighting**: `editor.js` uses `HemisphereLight` + 2 `DirectionalLight`s with default tone mapping and no HDRI environment map (`scene.environment`), leaving skin looking plastic and eyes lifeless without corneal catchlights.

---

## 2. Primary-Source Research & Open-Source Foundations

### 2.1 Multi-View & Monocular 3D Face Reconstruction
| Framework | Venue / Source | Core Contribution | Browser / Production Relevance |
|---|---|---|---|
| **3DDFA_V2** | ECCV 2020 · [cleardusk/3DDFA_V2](https://github.com/cleardusk/3DDFA_V2) | Fast, stable 3D Dense Face Alignment (MobileNet backbone regressing 3DMM shape, expression, and pose). | Ships official ONNX export (`TDDFA_ONNX.py`), suitable for `onnxruntime-web` (`WASM`/`WebGPU`) real-time 3DMM fitting. |
| **DECA** | SIGGRAPH 2021 · [YadiraF/DECA](https://github.com/YadiraF/DECA) | Animatable FLAME model with coarse shape + detail displacement map (wrinkles) and spherical-harmonics lighting. | Reference architecture for separating **albedo**, **lighting**, and **high-frequency displacement** from in-the-wild photos. |
| **EMOCA** | CVPR 2022 · [radekd91/emoca](https://github.com/radekd91/emoca) | Emotion-consistent monocular FLAME reconstruction. | Prevents expression bleed (e.g., smiling in a photo distorting neutral lip/cheek geometry). |
| **MICA** | ECCV 2022 · [Zielon/MICA](https://github.com/Zielon/MICA) | Metric-scale 3D face shape using ArcFace identity embeddings mapped to FLAME. | Solves the "generic average face" problem by preserving true craniofacial proportions. |
| **HRN** | CVPR 2023 · [youngLBW/HRN](https://github.com/youngLBW/HRN) | Hierarchical Representation Network: decomposes geometry into low-, mid-, and high-frequency details + de-retouching. | Ideal blueprint for baking mid/high-frequency detail into **normal/displacement maps** on a low-poly (40k tri) mesh. |
| **Pixel3DMM** | arXiv 2025 · [simongiebenhain.github.io/pixel3dmm](https://simongiebenhain.github.io/pixel3dmm) | ViT/DINO screen-space surface normal and UV coordinate priors to constrain 3DMM optimization. | Dramatically improves profile/oblique contour accuracy where 2D landmarks fail. |
| **NextFace / FFHQ-UV** | [abdallahdib/NextFace](https://github.com/abdallahdib/NextFace) · CVPR 2023 | Normalized facial UV albedo estimation and delighting. | Shows how to extract clean, shadow-free UV skin textures from uncontrolled photos. |

### 2.2 Multi-View Texture Projection, Delighting & UV Blending
To make a character look like the actual person (not just a similar-shaped mannequin), **multi-view UV texture projection** is essential:
1. **Multi-Angle Capture (5 views recommended)**: Front (`0°`), Left/Right 3/4 (`±30°`), and Left/Right Profile (`±60°`), with neutral expression and diffused lighting.
2. **Perspective & Pose Alignment**: Solve 6-DoF head pose + camera focal length via PnP (`solvePnP`) against the 3D mesh rather than 2D similarity (`alignFlat`).
3. **Intrinsic Decomposition (Delighting)**: Estimate low-order Spherical Harmonics (SH) illumination per view and divide out shading/specular highlights before projection so shadows don't bake onto the face.
4. **Angle-Weighted Multi-Band Blending**: Project each view into the shared UV space in a WebGPU/WebGL pass, weighting each texel by $(\mathbf{N} \cdot \mathbf{V})^p$ (favoring surface normals facing the camera) and fusing seams with **Laplacian pyramid (multi-band) blending** or **Poisson gradient-domain blending** so low-frequency skin tone transitions smoothly while pores and stubble stay sharp.

### 2.3 Real-Time AAA ("GTA VI / MetaHuman") Rendering in Three.js & VRM 1.0
Per **SIGGRAPH Digital Human** & **Unreal MetaHuman** rendering standards, photorealism on a 40k-triangle budget comes from **materials, maps, and lighting**, not raw polygon count:

1. **Skin (Dual-Lobe Specular + Micro-Normal + SSS)**:
   - **Normal & Roughness Maps**: Bake pore-level normal maps and spatially varying roughness maps (oilier T-zone `~0.35`, drier cheeks `~0.65`) instead of a flat `0.7`.
   - **Subsurface Scattering (SSS)**: In Three.js (`MeshPhysicalMaterial`), combine `transmission` / `thickness` (for ear/nose-tip translucency) or a custom screen-space / wrapped-diffuse SSS shader (`SubsurfaceScatteringShader`) with dual-lobe specular (broad micro-roughness + sharp sebum lobe).
2. **Eyes (Refraction & Wet Cornea)**:
   - Separate the inner **iris/sclera** mesh from an outer transparent **cornea** dome (`IOR ≈ 1.336`, `clearcoat: 1.0`, `clearcoatRoughness: 0.03`). This produces crisp environmental catchlights and realistic iris depth/parallax.
3. **Hair (Anisotropic Cards + Sheen)**:
   - Use textured hair cards with root-to-tip alpha, tangent/normal maps, and ambient occlusion.
   - Apply `MeshPhysicalMaterial` `anisotropy` (stretched Kajiya-Kay / Marschner-style highlights along strands) and `sheen` (soft rim scatter).
4. **Scene & IBL**:
   - Generate a prefiltered HDR environment map (`PMREMGenerator` + `RGBELoader`) for `scene.environment`, enable `ACESFilmicToneMapping`, and use a 3-point shadow-casting rig (key, soft fill, rim light).
5. **VRM 1.0 Compatibility (`vrm-c/vrm-specification`)**:
   - VRM 1.0 is built on glTF 2.0. Standard PBR (`pbrMetallicRoughness`) plus Khronos extensions—**`KHR_materials_clearcoat`**, **`KHR_materials_sheen`**, and **`KHR_materials_anisotropy`**—are valid glTF 2.0 extensions natively parsed by Three.js `GLTFLoader` / `MeshPhysicalMaterial` alongside `VRMC_vrm` and `VRMC_springBone` (without forcing anime `VRMC_materials_mtoon`).

---

## 3. Recommended Upgrade Roadmap for `vrm-avatar-maker`

### Phase 1 — Immediate Browser-Only Quality & Realism Gains (No New ML Models)
1. **Rendering & Lighting Overhaul ([editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js), [preview.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/preview.js))**:
   - Enable `ACESFilmicToneMapping`, add a bundled lightweight HDRI (`PMREMGenerator`) for `scene.environment`, and enable shadow mapping on the key light + rim light.
   - Add baked **normal**, **roughness**, and **AO** maps for MakeHuman skin, clothes, and hair cards.
   - Upgrade eye materials with a wet clearcoat cornea (`clearcoat: 1.0, clearcoatRoughness: 0.04`) and hair materials with `anisotropy` + `sheen`.
   - Export `KHR_materials_clearcoat`, `KHR_materials_sheen`, and `KHR_materials_anisotropy` in [vrm-export.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/vrm-export.js), and enforce the 16-material and 20 MB file-size limits.
2. **Capture & Solver Fixes ([photo-fit.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/lib/photo-fit.js), [editor.js](file:///Users/jayesh/Documents/Family/vrm-avatar-maker/web/editor/editor.js))**:
   - Expand capture to **5 guided angles** (front, `±25°` 3/4, `±55°` profile) with blur/exposure quality gating before accepting a frame.
   - Replace `alignFlat` + `20°` `faceCamera` with **perspective PnP** (`solvePnP`) and estimated focal length so selfie distortion stops corrupting nose/jaw sliders.
   - Add brow, eye-spacing/tilt, jaw, and ear modifiers to `FIT_FACE`, lower regularization `λ` (e.g. `0.08 → 0.02`), and white-balance skin/hair/iris samples using sclera/gray-world normalization.

### Phase 2 — Client-Side ONNX/WebGPU 3DMM & Multi-View UV Texture Projection
1. **3DMM Parameter Regression in Browser**:
   - Run a quantized `3DDFA_V2` (or lightweight FLAME encoder) `.onnx` model via `onnxruntime-web` (`WebGPU` / `WASM`) to get true 3D pose, identity shape, and expression decoupling.
2. **Multi-View UV Albedo Projection & Delighting**:
   - Project the 5 captured photos onto the MakeHuman face UV island using a WebGL/WebGPU shader weighted by $(\mathbf{N} \cdot \mathbf{V})^p$, delight via SH illumination estimation, and blend seams with Laplacian pyramid blending into the base skin texture (matching color at the neck/ear boundary).

### Phase 3 — Optional High-Fidelity Server / Local GPU Mode
- For users wanting true **GTA VI / MetaHuman** digital-double fidelity, offer an optional local/cloud Python worker running **MICA** (metric 3D shape) + **HRN** or **NextFace** (delighted 2K albedo + pore-level normal/displacement maps) and exporting a compliant 40k-triangle VRM 1.0 / GLB.
