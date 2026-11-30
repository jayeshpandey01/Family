---
name: photo-avatar-fitting
description: Modify or debug the browser-only photo-to-avatar pipeline (5-angle webcam capture, MediaPipe landmarks/hair segmentation, quality gating, perspective PnP/FOV solving, and multi-view facial UV texture projection).
---

# Photo-to-Avatar Fitting & UV Projection

Use this skill when working on `web/lib/photo-fit.js`, `web/lib/photo-texture.js`, `web/lib/photo-bias.json`, or the photo-fitting flow in `web/editor/editor.js`.

## Pipeline Stages
1. **Capture & Quality Gate** (`cameraShots` in `editor.js`, `frameQuality` in `photo-fit.js`):
   - Guided 5-angle capture: Straight (`0°`), Left/Right 3/4 (`18°–34°`), Left/Right Profile (`38°–62°`).
   - `frameQuality` rejects blurry frames (Laplacian variance < 18), over/under-exposed frames, and strong smiles/blinks before capture.
2. **Perspective Pose & FOV** (`estimatePosePnP`, `estimateBestFov` in `photo-fit.js`, `findAngle` in `editor.js`):
   - Searches candidate FOVs `[24, 34, 46, 58]` and refines `(yaw, pitch, roll, fovDeg)` against `ourFacePoints`.
3. **Shape Fitting** (`fromPhotos` in `editor.js`, `solveBounded` in `photo-fit.js`):
   - Solves 18 MakeHuman face modifiers (`FIT_FACE`, including `earSize`, `earWing`, `earPointed`) + `african`/`asian` ancestry weights over 3 Gauss-Newton rounds with `λ = 0.02`.
4. **White-Balanced Color Sampling** (`whiteBalanceGain`, `applyWhiteBalance`, `sampleColors`):
   - Normalizes skin, iris, and hair samples using sclera white balance before mapping `recipe.skin.tone`, `recipe.eyes`, and `recipe.hair.color`.
5. **Multi-View Facial UV Projection** (`projectFaceTexture`, `compositeFacePatch` in `photo-texture.js`):
   - Projects all views onto MakeHuman's face UV island weighted by `(N · V)^2.5`, matches perimeter RGB to the base skin, and feather-blends onto `skinCanvas`.
   - `applyRecipe(next, { keepFacePatch })` clears `facePatchCanvas` unless `keepFacePatch: true` is passed.
