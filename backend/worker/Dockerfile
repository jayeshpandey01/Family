FROM python:3.11-slim

WORKDIR /app

ARG INSTALL_BLENDER=false
ARG BLENDER_VERSION=4.2.3
ARG VRM_ADDON_VERSION=2.20.80

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && if [ "$INSTALL_BLENDER" = "true" ]; then \
        apt-get install -y --no-install-recommends \
            curl xz-utils libxi6 libgl1-mesa-glx libsm6 libxrender1 libfontconfig1 xvfb; \
        curl -fsSL "https://download.blender.org/release/Blender4.2/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
            -o /tmp/blender.tar.xz \
        && mkdir -p /opt/blender \
        && tar -xf /tmp/blender.tar.xz -C /opt/blender --strip-components=1 \
        && ln -sf /opt/blender/blender /usr/local/bin/blender \
        && rm -f /tmp/blender.tar.xz; \
        curl -fsSL "https://github.com/saturday06/VRM-Addon-for-Blender/releases/download/${VRM_ADDON_VERSION}/VRM_Addon_for_Blender-${VRM_ADDON_VERSION}.zip" \
            -o /tmp/vrm_addon.zip \
        && blender --background --python-expr "import bpy; bpy.ops.preferences.addon_install(filepath='/tmp/vrm_addon.zip', overwrite=True); bpy.ops.preferences.addon_enable(module='VRM_Addon_for_Blender'); bpy.ops.wm.save_userpref()" \
        && rm -f /tmp/vrm_addon.zip; \
    fi \
    && rm -rf /var/lib/apt/lists/*

ENV VRM_BUILDER_BACKEND=stub

RUN pip install --no-cache-dir uv

COPY pyproject.toml ./
RUN uv pip install --system --no-cache .

COPY assets ./assets
COPY worker ./worker

CMD ["python", "-m", "worker.main"]
