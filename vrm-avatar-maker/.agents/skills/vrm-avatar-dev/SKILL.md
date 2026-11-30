---
name: vrm-avatar-dev
description: Run the local dev server, syntax-check ES modules, test editor/fix/handoff/viewer pages, and validate exported VRM 1.0 / GLB files against So Many Rooms budgets.
---

# VRM Avatar Maker Dev & Verification

Use this skill when starting the project, testing changes in the browser, or validating exported `.vrm` / `.glb` files.

## 1. Local Dev Server
- Start the server from repo root:
  ```sh
  python3 tools/devserver/serve.py
  ```
- For camera testing from another device on LAN (requires HTTPS for `getUserMedia`):
  ```sh
  python3 tools/devserver/serve.py --lan --https
  ```
- Key URLs (default port `5288`):
  - Editor: `http://127.0.0.1:5288/web/editor/`
  - Fix my VRM: `http://127.0.0.1:5288/web/fix/`
  - Handoff demo: `http://127.0.0.1:5288/web/handoff/demo.html`
  - Seat viewer: `http://127.0.0.1:5288/tools/viewer/`

## 2. Syntax & Module Checks
Run `node --check` on every modified JS file before finishing:
```sh
for f in web/editor/editor.js web/fix/fix.js web/lib/*.js; do node --check "$f" || exit 1; done
```

## 3. Budget & glTF Validation
- Enforce in `web/editor/editor.js`:
  - `MAX_TRIANGLES = 40000`
  - `MAX_MATERIALS = 16`
  - `MAX_BYTES = 20 * 1024 * 1024`
- Validate exported files (if `gltf-validator` is installed in `~/dev/gltf-validator/`):
  ```sh
  node scripts/validate-gltf.mjs out/*.vrm
  ```
