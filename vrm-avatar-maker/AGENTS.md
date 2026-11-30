# VRM Avatar Maker — Agent Guidelines

## Project Overview
Browser-based VRM 1.0 & GLB avatar creator built from CC0 MakeHuman assets, with zero build step and zero server uploads.

- **Web Editor**: `web/editor/index.html`, `web/editor/editor.js`
- **Core Libraries (`web/lib/`)**:
  - `avatar-core.js` — loads compressed binary assets (`web/assets/*.bin.gz`), morphs MakeHuman base mesh, fits `.mhclo` items
  - `photo-fit.js` — MediaPipe Face Landmarker & Hair Segmenter, `frameQuality`, white balance, perspective PnP (`estimatePosePnP` / `estimateBestFov`), bounded least squares
  - `photo-texture.js` — multi-view facial UV texture projection & feathered perimeter-matched compositing
  - `procedural-maps.js` — procedural studio IBL (`PMREMGenerator`) and tileable skin/hair/cloth normal & roughness maps
  - `vrm-export.js` — VRM 1.0 (`VRMC_vrm`, `VRMC_springBone`) & glTF 2.0 PBR (`KHR_materials_clearcoat`, `KHR_materials_sheen`, `KHR_materials_anisotropy`) binary exporter
  - `preview.js` — live Three.js preview (seated/standing poses, expressions, blinking, spring bones)
  - `vrm-fix.js`, `cloth.js`, `springs.js`
- **Other Pages**: `web/fix/` (Fix my VRM), `web/handoff/demo.html` (`postMessage` handoff), `tools/viewer/index.html` (VRM seat test)
- **Asset Pipeline**: `pipeline/` (Python/Blender 5.2 + MPFB 2 scripts) -> `assets/` & `web/assets/`

## Hard Budgets & Constraints
Every exported VRM must fit the So Many Rooms budget:
- **Triangles**: `<= 40,000` (`MAX_TRIANGLES`)
- **Materials**: `<= 16` (`MAX_MATERIALS`)
- **Textures**: `<= 2048 px` opaque JPEG / `<= 1024 px` cutout PNG
- **File size**: `<= 20 MB` (`MAX_BYTES`)
- **Privacy & Offline**: No external network requests at runtime; all dependencies are vendored in `web/vendor/`.
- **Licensing**: All avatar assets must be CC0 (`ASSETS.md`, verified by `pipeline/make_credits.py`).

## Commands
- **Start local dev server**: `python3 tools/devserver/serve.py` (serves `http://127.0.0.1:5288/web/editor/`; add `--lan --https` for mobile/camera testing).
- **JS syntax check**: `node --check web/editor/editor.js web/lib/*.js` (run per file in a loop or `&&`).
- **Validate exported glTF/VRM**: `node scripts/validate-gltf.mjs <file.vrm>` (requires `gltf-validator` in `~/dev/gltf-validator/`).
