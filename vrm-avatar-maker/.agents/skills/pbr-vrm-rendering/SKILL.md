---
name: pbr-vrm-rendering
description: Modify Three.js lighting, studio IBL, procedural normal/roughness maps, MeshPhysicalMaterial shaders, and VRM 1.0 / glTF 2.0 PBR extensions in editor, preview, and exporter.
---

# PBR Rendering & VRM 1.0 Export

Use this skill when updating materials, lighting, preview rendering, or glTF/VRM export (`web/lib/procedural-maps.js`, `web/lib/preview.js`, `web/lib/vrm-export.js`, `web/editor/editor.js`).

## Rendering Setup
- **Tone Mapping & Shadows**: `ACESFilmicToneMapping` (`exposure: 1.05`), `PCFSoftShadowMap`, 3-point key/fill/rim lighting, and `scene.environment = createStudioEnv(renderer)`.
- **Materials (`THREE.MeshPhysicalMaterial`)**:
  - **Skin (`bodyMesh`)**: `skinDetailMaps()` pore normal + roughness map, `clearcoat: 0.12`, `sheen: 0.15`.
  - **Eyes**: `roughness: 0.08`, `clearcoat: 1.0`, `clearcoatRoughness: 0.03`, `ior: 1.336`.
  - **Hair**: `anisotropy: 0.75`, `sheen: 0.5`, `hairDetailMaps()` strand normal/roughness.
  - **Clothes**: `sheen: 0.35`, `clothDetailMaps()` weave normal/roughness.

## VRM 1.0 & GLB Export (`writeVRM`)
- Emits `VRMC_vrm` (`1.0`), optional `VRMC_springBone`, and standard glTF 2.0 PBR textures (`normalTexture`, `metallicRoughnessTexture`).
- Emits `KHR_materials_clearcoat`, `KHR_materials_sheen`, and `KHR_materials_anisotropy` when configured on a mesh, deduplicating `extensionsUsed`.
- `plainGLB()` in `editor.js` strips `VRMC_*` extensions while keeping `KHR_materials_*`, skeleton, and morph targets.
