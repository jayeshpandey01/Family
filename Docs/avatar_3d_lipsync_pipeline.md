# Image & Video → 3D Animatable Avatar with Lip-Sync & Animation
## Primary-Source Research & Modular Pipeline Breakdown — Personal AI World

**Date:** 2026-11-27  
**Scope:** End-to-end engineering research and piece-by-piece breakdown for converting user-uploaded images or videos into a controllable, photorealistic 3D avatar with real-time lip-sync (English + Hindi/Indic) and facial/body animation.  
**Related:** For automated **Photo → `.vrm` (VRM 1.0)** generation via headless Blender, see [image_to_vrm_research.md](./image_to_vrm_research.md).  
**Target Stack:** FastAPI + Python GPU Workers + Redis/Temporal + PostgreSQL + S3/MinIO | React + Vite + Three.js / React Three Fiber (`WebGL2` / `WebGPURenderer`) + Tauri (60 FPS) + Capacitor (30 FPS).

---

## Executive Summary & Commercial License Guardrails

Converting a photo or video into a talking 3D avatar is **not** a single model call—it is a 6-piece pipeline where **commercial licensing** and **rigging topology** are the two biggest traps:

1. **Generic Image-to-3D (`SF3D`, `TRELLIS`) Fails for Speech:** They output static, fused meshes with arbitrary topology—no separated jaw/teeth/eyeballs and no ARKit 52 blendshapes. Driving speech on them causes severe lip/jaw tearing.
2. **Critical Non-Commercial License Traps (Do NOT Ship):**
   - **FLAME 2017 / 2019 / 2020:** Non-commercial research only. You **must** use **FLAME 2023 Open (`CC-BY-4.0`)**.
   - **LAM pretrained weights (`LAM_human_model.tar`):** `CC-BY-NC-4.0` (code is Apache-2.0, but weights are non-commercial).
   - **`GaussianAvatars`, `SplattingAvatar`, `DECA`, `MICA`:** Non-commercial / research-only licenses.
   - **`LivePortrait` default face detector (`InsightFace buffalo_l`):** Non-commercial. Must swap for **MediaPipe (`Apache-2.0`)**.
3. **Recommended Commercial-Safe Architecture:**
   - **Track A (MVP / Fast Fallback — Weeks 1–5):** Rigged `.glb` / `.vrm` (`@pixiv/three-vrm` / `TalkingHead`, MIT) + `LivePortrait` (MIT, with MediaPipe detector) for 2D photorealistic fallback.
   - **Track B (Photorealistic 3DGS Production — Weeks 6–10):** **FLAME 2023 Open (`CC-BY-4.0`)** + **`FlashAvatar` (`MIT` code)** or custom **`gsplat-flame-avatar-renderer` (`MIT`)** pipeline, compressed to **`.spz` (`MIT`)** and rendered in Three.js via **`sparkjsdev/spark` (`MIT`)** or **`WebGPURenderer`**.
   - **Hindi + English Lip-Sync:** Pair `IndicF5` (`MIT`) with **`HeadAudio` (`MIT`)** client-side MFCC worklet for zero-latency language-agnostic visemes, or backend **`WhisperX` / `IndicMFA` + `eSpeak-NG -v hi --ipa`** mapped to Oculus 15 visemes, layered with **`wav2arkit_cpu` (`Apache-2.0` ONNX)** for expressive 52-ARKit blendshapes.

---

## End-to-End Architecture Overview

```mermaid
flowchart TB
    subgraph P1["Piece 1: Capture & Preprocessing (API + Media Worker)"]
        IN["User Photo / Video Upload"] --> VAL["Consent, Liveness & Quality Gate"]
        VAL --> DET["MediaPipe Face/Landmark Align (Apache-2.0)"]
        DET --> SEG["Background Matting & Frame Selection"]
    end

    subgraph P2["Piece 2 & 3: 3D Reconstruction & Rigging (GPU Worker)"]
        SEG -->|Single Photo| R1["FLAME 2023 Open + 3DGS Canonical Fit"]
        SEG -->|1-3m Video| R2["FlashAvatar (MIT) / FLAME Tracking + 3DGS"]
        SEG -->|Fallback 2D| R3["LivePortrait Feature Extraction (MIT + MediaPipe)"]
        R1 --> BIND["Triangle-Frame Gaussian Binding + 52 ARKit Rig"]
        R2 --> BIND
    end

    subgraph P6["Piece 6: Compression & Delivery"]
        BIND --> PKG["Pack .spz / .glb (Draco + KTX2 + Meshopt)"]
        PKG --> S3["Private S3 / CDN + Avatar Manifest"]
    end

    subgraph P4["Piece 4 & 5: Real-Time Voice, Lip-Sync & Animation"]
        TTS["IndicF5 / Chatterbox TTS"] --> ALIGN["HeadAudio MFCC / WhisperX + eSpeak-NG G2P"]
        TTS --> ONNX["wav2arkit_cpu (ONNX 30 FPS)"]
        ALIGN --> VISEME["Oculus 15 Visemes"]
        ONNX --> ARKIT["ARKit 52 Blendshapes"]
        VISEME --> THREE["Three.js / R3F Runtime (Spark / three-vrm)"]
        ARKIT --> THREE
        PROC["Procedural Blink, Gaze, Idle & LLM Actions"] --> THREE
    end

    S3 --> THREE
```

---

## Piece 1: Input Capture, Consent & Preprocessing

Before running any 3D reconstruction, raw user media must pass deterministic validation and normalization.

### 1.1 Input Modes
| Mode | User Input | Best Use Case | Reconstruction Quality |
| :--- | :--- | :--- | :--- |
| **Single Photo** | 1 front-facing, neutral-expression, even-lit photo ($\ge 1024\times 1024$) | Instant onboarding; low friction | Good frontal realism; inferred back/side |
| **Multi-View Photos** | 3–5 photos (front, $\pm 30^\circ$ yaw, smile) | Better side profile & identity consistency | High; captures ear/jawline geometry |
| **Monocular Video** | 1–3 min video (head turns, varied expressions, speech) | Highest photorealism (`FlashAvatar`) | Very high; dynamic wrinkles & teeth |

### 1.2 Preprocessing Pipeline Steps
1. **Consent & Liveness Gate:** Verify active `agent_consents` record for visual likeness before enqueueing GPU work. Reject occluded, blurry, or multi-face frames unless explicitly cropped.
2. **Commercial-Safe Face Detection & Alignment:**
   - Use **MediaPipe Face Landmarker (`Apache-2.0`)** instead of InsightFace (`buffalo_l` is non-commercial).
   - Extract 478 3D face landmarks, head pose (`yaw`, `pitch`, `roll`), and inter-ocular normalization crop ($512\times 512$ or $1024\times 1024$).
3. **Background Matting & Lighting Check:**
   - Run foreground segmentation (e.g., **MODNet** or **Robust Video Matting / RVM** — verify MIT/Apache weights) to isolate head/shoulders on clean alpha.
   - Flag severe shadows or overexposure back to the user before spending GPU minutes.
4. **Audio Extraction (for Video):** Extract 16 kHz mono PCM via `ffmpeg` for optional voice-cloning reference pairing (separate voice consent required).

---

## Piece 2: 3D Avatar Reconstruction & Model Evaluation

### 2.1 Single-Image & Monocular-Video 3DGS Head Models
| Project | Source / Paper | Code License | Weights / Deps License | Commercial Safe? | Speed & Hardware |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **LAM (Large Avatar Model)** | [`aigc3d/LAM`](https://github.com/aigc3d/LAM) ([arXiv:2502.17796](https://arxiv.org/abs/2502.17796)) | Apache-2.0 | Weights (`LAM_human_model.tar`): **`CC-BY-NC-4.0`** | **NO** (NC weights) | ~1.4s forward pass; 562 FPS (A100), 110+ FPS (mobile) |
| **GAGAvatar** | [`xg-chu/GAGAvatar`](https://github.com/xg-chu/GAGAvatar) ([arXiv:2410.07971](https://arxiv.org/abs/2410.07971)) | CC-BY-4.0 | Depends on FLAME + `GAGAvatar_track` | **Conditional** (pair with FLAME 2023 Open) | Single forward pass; ~67 FPS (A100); 2.5–4 GB VRAM |
| **FlashAvatar** | [`USTC3DV/FlashAvatar-code`](https://github.com/USTC3DV/FlashAvatar-code) ([arXiv:2312.02214](https://arxiv.org/abs/2312.02214)) | **MIT** | Depends on FLAME + RVM + face parsing | **Conditional** (use FLAME 2023 Open `CC-BY-4.0`) | 1–3 min video; **minutes** to train (RTX 3090); >300 FPS |
| **gsplat-talkinghead** | [`NavodPeiris/gsplat-talkinghead`](https://github.com/NavodPeiris/gsplat-talkinghead) | **MIT** | FLAME `.zip` bundle + `wav2arkit_cpu` (`Apache-2.0`) | **Code YES** (generate own FLAME 2023 Open bundles) | Client WebGL + 30 FPS ONNX CPU |
| **GaussianAvatars** | [`ShenhanQian/GaussianAvatars`](https://github.com/ShenhanQian/GaussianAvatars) (CVPR '24) | Proprietary / NC | Inria 3DGS NC + FLAME | **NO** | Hours on RTX 3090/4090 |
| **SplattingAvatar** | [`initialneil/SplattingAvatar`](https://github.com/initialneil/SplattingAvatar) (CVPR '24) | `CC-BY-NC-SA 4.0` | Inria 3DGS NC | **NO** | 1–3 hours on RTX 3090 |

### 2.2 Parametric 3DMMs & Generic Image-to-3D
- **FLAME (`FLAME 2023 Open`):** `CC-BY-4.0` (commercial-safe with attribution). Older FLAME 2017/2019/2020 releases are non-commercial.
- **DECA (`yfeng95/DECA`) & MICA (`Zielon/MICA`):** **Non-commercial** scientific research only.
- **SMIRK (`georgeretsi/smirk`):** Code is MIT, but default dependencies include non-commercial FLAME/EMOCA components that must be replaced.
- **Generic Image-to-3D (`Stability-AI/stable-fast-3d`, `microsoft/TRELLIS`):**
  - `TRELLIS` is MIT (code + weights); `SF3D` uses Stability AI Community License (< $1M revenue free).
  - **Limitation:** Output static, fused meshes with no facial landmarks, no inner mouth/teeth/eyeballs, and no blendshapes. Only useful for **static room props/objects**, not speaking avatars.

### 2.3 2D Photorealistic Fallback (`LivePortrait`)
- [`KwaiVGI/LivePortrait`](https://github.com/KwaiVGI/LivePortrait): Code & weights are **MIT**, **except** default face detection uses InsightFace (`buffalo_l`, non-commercial).
- **Commercial Fix:** Swap InsightFace for MediaPipe (`Apache-2.0`). Compile via ONNX/TensorRT (`FasterLivePortrait`) to achieve **30+ FPS** on 6–8 GB VRAM (12–24 GB recommended).

---

## Piece 3: Rigging, Blendshapes & Gaussian-Mesh Binding

To animate a photorealistic face cleanly in Three.js, every avatar—whether mesh or 3DGS—must speak a standardized expression protocol.

### 3.1 Standard Control Targets
1. **ARKit 52 Blendshapes:** Industry standard for expressive faces (`jawOpen`, `mouthSmileLeft`, `mouthFunnel`, `mouthPucker`, `eyeBlinkLeft`, `browInnerUp`, etc.).
2. **Oculus 15 Visemes:** Compact phoneme-visual shapes (`sil`, `PP`, `FF`, `TH`, `DD`, `kk`, `CH`, `SS`, `nn`, `RR`, `aa`, `E`, `IH`, `O`, `U`) driven by speech.
3. **FLAME Parameters:** Shape ($\beta$), expression ($\psi$, 50–100 PCA components), and articulated jaw/neck/eye pose ($\theta$).

### 3.2 Mapping Chain
```text
Audio / TTS ──▶ Oculus 15 Visemes ──┐
                                    ├──▶ ARKit 52 Blendshapes ──▶ FLAME (ψ, θ) or GLB Morph Targets
Emotion / Blink / Gaze ─────────────┘
```
- **FLAME $\leftrightarrow$ ARKit 52:** Mapped via a precomputed linear regression matrix ($\mathbf{y} = \mathbf{x}\mathbf{M}$, e.g. `gs-face-mocap2flame`) or deformation transfer onto a canonical FLAME mesh equipped with 52 ARKit morph targets.
- **ARKit 52 $\leftrightarrow$ Oculus 15:** Linear combinations of mouth/jaw blendshapes (e.g., `PP` $\leftarrow$ `mouthClose` + `mouthRollLower`/`Upper`; `O` $\leftarrow$ `mouthFunnel` + `jawOpen`).

### 3.3 Binding 3D Gaussians to Rigged Mesh Triangles
In `GaussianAvatars` / `LAM` / `gsplat-flame-avatar-renderer`, 3D Gaussians are parented to triangles on the underlying FLAME mesh so no heavy neural network is needed per frame in the browser:
1. Each mesh triangle $t$ defines a **local coordinate frame**: centroid $T$, rotation matrix $\mathbf{R}_t$ (built from one normalized edge vector, the triangle face normal, and their cross product), and isotropic scale factor $k$ (derived from edge lengths).
2. Each Gaussian stores local coordinates $(\mu_l, \mathbf{R}_l, s_l)$ relative to its parent triangle.
3. Every animation frame (via Linear Blend Skinning + blendshapes in WebGL vertex shader or WASM):
   $$\mu = \mathbf{R}_t \mu_l + T, \qquad \mathbf{R} = \mathbf{R}_t \mathbf{R}_l, \qquad s = k \cdot s_l$$

```javascript
// Verified pattern: @myned-ai/gsplat-flame-avatar-renderer (MIT)
import { GaussianSplatRenderer } from 'gsplat-flame-avatar-renderer';

const renderer = await GaussianSplatRenderer.create(
  document.getElementById('avatar-container'),
  avatarManifest.bundleUrl, // FLAME-backed .zip bundle
  {
    backgroundColor: '0x000000',
    getChatState: () => agentState, // 'Idle' | 'Listening' | 'Thinking' | 'Responding'
    getExpressionData: () => currentArkit52Weights, // { jawOpen: 0.42, mouthSmileLeft: 0.2, ... }
  }
);
```

---

## Piece 4: Audio-Driven Lip-Sync (English + Hindi / Indic)

Because `IndicF5` (`AI4Bharat/IndicF5`, MIT) outputs raw audio without viseme timestamps, Personal AI World needs a dual-strategy lip-sync pipeline:

### 4.1 Strategy A — Acoustic-Direct (Zero Alignment Latency)
- **`met4citizen/HeadAudio` (MIT):** Browser `AudioWorklet` (`headworklet.mjs`) computing **MFCC** features and classifying them via Gaussian prototypes + Mahalanobis distance into **Oculus 15 viseme weights (`0..1`)** in real time. Language-agnostic and works immediately on streamed PCM chunks.
- **`myned-ai/wav2arkit_cpu` (`Apache-2.0`):** Single ONNX model fusing `wav2vec2-base-960h` + `LAM_audio2exp` to predict **52 ARKit blendshapes at 30 FPS** on CPU or `onnxruntime-web`. *(Note: benchmark on Hindi retroflexes/aspirates since its backbone is English `wav2vec2-base-960h`.)*

### 4.2 Strategy B — Forced Alignment + Devanagari G2P (Highest Hindi Precision)
For pre-synthesized turns or high-precision Hindi speech from `IndicF5`:
1. **Text → IPA:** Run `eSpeak-NG` (`espeak-ng -v hi -q --ipa "..."`) or `IndicMFA` G2P (handles Devanagari schwa deletion).
2. **Audio + Text → Timestamps:** Align audio with `WhisperX` (word/sub-word timestamps) or **Montreal Forced Aligner (MFA)** with Hindi dictionary (exact phoneme intervals).
3. **Hindi IPA → Oculus 15 Viseme Table:**

| Hindi / Devanagari Phonemes | IPA | Oculus Viseme | Visual Shape |
| :--- | :--- | :--- | :--- |
| प, फ, ब, भ, म | `p, pʰ, b, bʱ, m` | `PP` | Lips pressed together |
| फ़, व | `f, v, ʋ` | `FF` | Upper teeth on lower lip |
| त, थ, द, ध, ट, ठ, ड, ढ, ल | `t̪, d̪, ʈ, ɖ, l` | `DD` | Tongue tip / jaw slightly open |
| न, ण | `n, ɳ` | `nn` | Nasal alveolar/retroflex |
| स, ज़, श, ष | `s, z, ʃ, ʂ` | `SS` / `CH` | Teeth close, slight spread/pucker |
| च, छ, ज, झ | `tʃ, tʃʰ, dʒ, dʒʱ` | `CH` | Rounded lip protrusion |
| र | `r, ɾ` | `RR` | Slight lip rounding |
| क, ख, ग, घ, ह | `k, kʰ, g, gʱ, h` | `kk` | Open back articulation |
| अ, आ | `ə, ɑː, a` | `aa` | Wide jaw open |
| इ, ई, ए, ऐ | `i, ɪ, e, ɛ` | `IH` / `E` | Spread lips |
| उ, ऊ, ओ, औ | `u, ʊ, o, ɔ` | `U` / `O` | Rounded / pursed lips |

```javascript
// Verified pattern: met4citizen/TalkingHead (MIT)
head.speakAudio({
  audio: audioBuffer,
  words: ['नमस्ते', 'दुनिया'],
  wtimes: [100, 550],
  wdurations: [400, 450],
  visemes: ['viseme_nn', 'viseme_aa', 'viseme_PP', 'viseme_DD', 'viseme_sil'],
  vtimes: [100, 220, 350, 550, 950],
  vdurations: [120, 130, 200, 400, 200],
}, { avatarMood: 'happy', ttsVolume: 0.85 });
```

---

## Piece 5: Micro-Expressions, Gaze & Body Animation

Lip-sync alone looks robotic ("dead-eye" effect). The frontend `AvatarController` must layer four concurrent channels:

1. **Procedural Blinking & Micro-Saccades:** Randomized blink intervals (every 2.5–5s, 150ms curve) + subtle iris saccades so the avatar feels alive during `Idle` and `Listening`.
2. **Eye & Head LookAt:** Track camera or cursor via `vrm.lookAt.target` (`@pixiv/three-vrm`, MIT) with clamped neck/eye yaw limits.
3. **Body Idle & Gestures:** Play `.vrma` or Mixamo `.fbx` animations via `THREE.AnimationMixer` with cross-fade blending (`Idle`, `Nod`, `Wave`, `Thinking`) + spring bones for hair/clothing physics.
4. **LLM Allowlisted Action Events:** Backend streams structured JSON events over WebSocket alongside audio chunks:
   - `expression` (`happy`, `empathetic`, `curious`, `neutral`, intensity `0..1`, duration)
   - `look_at` (`camera`, `object_id`)
   - `animation` (`nod`, `wave`, `idle_rest`)

```javascript
// Verified pattern: @pixiv/three-vrm (MIT)
currentVrm.lookAt.target = lookAtTarget; // THREE.Object3D (camera or pointer)

function animate() {
  requestAnimationFrame(animate);
  const delta = clock.getDelta();
  if (currentVrm) {
    const blinkVal = Math.sin(clock.getElapsedTime() * 5) > 0.95 ? 1.0 : 0.0;
    currentVrm.expressionManager.setValue('blink', blinkVal);
    currentVrm.update(delta); // Evaluates expressions, lookAt, and spring bones
  }
  renderer.render(scene, camera);
}
```

---

## Piece 6: Compression, Browser Rendering & Device Tiers

| Layer | Format / Tool | License | Performance & Fit |
| :--- | :--- | :--- | :--- |
| **3DGS Asset Format** | **`.spz`** ([`nianticlabs/spz`](https://github.com/nianticlabs/spz)) | **MIT** | ~10× smaller than `.ply` (up to ~18× in v4 with parallel ZSTD); Khronos `KHR_gaussian_splatting_compression_spz` |
| **Mesh Avatar Format** | **`.glb`** (Draco + KTX2 + meshopt) | Open Std | 1–5 MB per rigged avatar; native `GLTFLoader` + morph targets + skeletal skinning |
| **WebGL2 Splat Renderer** | **`Spark`** ([`sparkjsdev/spark`](https://github.com/sparkjsdev/spark)) | **MIT** | Three.js `WebGLRenderer` integration + Rust/WASM LoD; supports `.spz` v4, `.ply`, `.splat`; dynamic "Dynos" shader graphs |
| **WebGPU Progressive Path** | **Three.js `WebGPURenderer`** | **MIT** | Native `GaussianSplat` + TSL + 32-bit GPU radix sort (~2ms for 6M+ splats in Chrome 113+ / Tauri) |
| **Mobile Optimization** | **Mobile-GS** principles | Research | Order-independent rendering, 1st-order SH distillation, vector quantization & pruning for **30 FPS** on Capacitor |

### Adaptive Quality Tiers (`PerformanceManager`)
- **Tier 1 (Desktop / Tauri / WebGPU):** Full 3DGS head + 3DGS room (`.spz`) + 52 ARKit blendshapes at **60 FPS**.
- **Tier 2 (Midrange Mobile / Capacitor / WebGL2):** Rigged `.glb` / `.vrm` with KTX2 textures + compressed `.spz` room (or static skybox) at **30 FPS**.
- **Tier 3 (Low-end Device / Fallback):** Server-streamed `LivePortrait` (MIT + MediaPipe) 2D portrait frames at **15–30 FPS**.

---

## Piece 7: Backend Contracts & Phased Implementation Plan

### 7.1 FastAPI Endpoints & Worker Jobs
- `POST /v1/agents/{id}/avatar/build` — Validates `agent_consents`, runs Piece 1 preprocessing, enqueues GPU worker job (`single_image` | `monocular_video` | `rigged_glb`). Returns `job_id`.
- `GET /v1/agents/{id}/avatar/manifest` — Returns signed S3/MinIO URLs for `.spz` / `.glb` assets, blendshape schema (`arkit52` | `oculus15`), LOD variants, and `avatar_version`.
- `WS /v1/conversations/{id}/stream` — Streams interleaved JSON frames:
  - `audio.chunk` (PCM/Opus + `chunk_id`)
  - `viseme.frames` (optional pre-aligned timestamps from `WhisperX` / `IndicMFA` + `eSpeak-NG`, or client falls back to `HeadAudio`)
  - `expression.event` (`{ "type": "expression", "mood": "warm", "intensity": 0.6 }`)
  - `turn.complete`

### 7.2 Phased Implementation Order
1. **Week 1 (Feasibility & License Gate):** Verify FLAME 2023 Open (`CC-BY-4.0`) + `FlashAvatar` (`MIT`) / `gsplat-flame-avatar-renderer` (`MIT`) on 1 test video and 1 test photo; confirm zero NC dependencies.
2. **Weeks 2–4 (Track A — Rigged Mesh + 2D Fallback):** Ship `@pixiv/three-vrm` + `TalkingHead` (`MIT`) in React Three Fiber with `HeadAudio` MFCC lip-sync + `LivePortrait` (MediaPipe) 2D fallback.
3. **Weeks 5–7 (Hindi Precision Lip-Sync):** Integrate `IndicF5` (`MIT`) + `eSpeak-NG -v hi --ipa` / `WhisperX` alignment → Hindi IPA-to-Oculus-15 viseme mapper + `wav2arkit_cpu` (`Apache-2.0`) expressive blendshapes.
4. **Weeks 8–10 (Track B — Photorealistic 3DGS Production):** Deploy GPU worker for FLAME-bound 3DGS → `.spz` v4 packaging → `Spark` / Three.js `WebGPURenderer` with adaptive Tier 1/2/3 `PerformanceManager`.
