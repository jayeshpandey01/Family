---
name: makehuman-asset-pipeline
description: Regenerate MakeHuman CC0 assets, derived low-poly parts, body-hide masks, makeup masks, and web/assets/ binaries using the Python/Blender pipeline.
---

# MakeHuman CC0 Asset Pipeline

Use this skill when adding or modifying catalog items, modifiers, expressions, or textures in `pipeline/` and `web/assets/`.

## Prerequisites
- **Blender 5.2** with the **MPFB 2** extension and CC0 MakeHuman asset packs installed.
- Every asset's own `.mhclo` / `.mhmat` header must declare **CC0** (some packs labeled CC0 contain non-CC0 items).

## Workflow
1. Edit `pipeline/catalog.json` (items and slots) or `pipeline/modifiers.json` (face shape sliders).
2. Generate derived parts, visors, body-coverage hides, and makeup masks:
   ```sh
   sh pipeline/make_parts.sh
   ```
3. Export compressed web binaries and textures to `web/assets/`:
   ```sh
   python3 pipeline/export_web_assets.py
   ```
4. Regenerate `ASSETS.md` and verify CC0 compliance (fails if any item lacks CC0):
   ```sh
   python3 pipeline/make_credits.py
   ```
