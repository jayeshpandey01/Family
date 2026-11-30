# CLAUDE.md

This file provides guidance to Claude Code when working in `vrm-avatar-maker`.

## Architecture
- Pure static ES-module web app in `web/` (no bundler, no `package.json`, no external CDN requests at runtime; libraries vendored in `web/vendor/`).
- Pre-generated MakeHuman CC0 assets live in `web/assets/`. Regeneration scripts live in `pipeline/` (requires Blender 5.2 + MPFB 2).
- `tools/devserver/serve.py` serves the repo root on `http://127.0.0.1:5288` and accepts `POST /save/<name>.vrm` into `out/`.

## Key Files
- `web/editor/editor.js` & `web/editor/index.html` — main avatar editor UI, 3D scene, photo fitting, and export trigger
- `web/lib/avatar-core.js` — binary asset loader & MakeHuman morph/clothing fitter
- `web/lib/photo-fit.js` & `web/lib/photo-texture.js` — 5-angle capture quality gate, PnP pose/FOV solver, and multi-view facial UV projection
- `web/lib/procedural-maps.js` — studio HDRI environment (`PMREMGenerator`) and procedural skin/hair/cloth normal & roughness maps
- `web/lib/vrm-export.js` — VRM 1.0 & glTF 2.0 PBR (`KHR_materials_*`) binary writer
- `web/lib/preview.js` — seated/standing VRM preview player

## Hard Limits
- Exported avatars must stay within: **40,000 triangles**, **16 materials**, **2048 px textures**, and **20 MB** file size.
- Never add external CDN imports or server-side uploads; keep everything 100% browser-local.

## Verification
- Syntax check all JS modules with `node --check <file>` after edits.
- Serve locally via `python3 tools/devserver/serve.py` and verify endpoints return `200`.
- Validate exported `.vrm`/`.glb` files with `node scripts/validate-gltf.mjs out/<file>.vrm` when `gltf-validator` is available.
