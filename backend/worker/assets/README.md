# Worker Avatar Assets

This directory holds the offline-authored `CC0` base humanoid VRM 1.0 template (`base_humanoid_vrm1.blend`).

To regenerate it inside Blender (with `VRM-Addon-for-Blender` `MIT` installed):

```bash
blender --background --python ../worker/avatar/vrm/build_base_template.py -- ./base_humanoid_vrm1.blend
```

When `VRM_BUILDER_BACKEND=stub` (default for CPU/CI), `DeterministicStubVrmBuilder` emits a valid VRM 1.0 `.vrm` binary directly in Python without requiring Blender or `base_humanoid_vrm1.blend`.
