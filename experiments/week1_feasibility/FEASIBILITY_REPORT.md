# Week-1 Feasibility & Commercial License Gate Report (Milestone 0.2)

## 1. Hardware & Environment Specs

| Property | Observed Value |
|---|---|
| **OS / Arch** | macOS (`arm64`) |
| **CPU / GPU** | Apple M5 (Metal 4, PyTorch `mps` available) |
| **System Memory** | 16.0 GB Unified Memory |
| **NVIDIA CUDA GPU** | None locally (cloud CUDA GPU required for 3DGS training & GPU RTF benchmarks) |
| **Media Tools** | `ffmpeg` (`/opt/homebrew/bin/ffmpeg` installed), `espeak-ng` (not installed locally) |

---

## 2. Part A — 3D Avatar Feasibility (`avatar_poc/`)

| Check / Pipeline | Status | Observed Metrics | Notes |
|---|---|---|---|
| **MediaPipe Preprocessing** (`preprocess.py`) | **PASS** | `1024x1024`, `478` landmarks, `blur_laplacian_var: 135.66`, `mean_luminance: 194.89`, `lighting_ok: true`, `25` frames @ 5 FPS, `160,078` B 16 kHz WAV, `4.55 s` | Uses `mediapipe.tasks.python.vision.FaceLandmarker` (`Apache-2.0`); zero InsightFace. |
| **`.ply` → `.spz` Compression** (`reconstruct_3dgs.py`) | **PASS** | `25,000` Gaussians: `1,400,361` B (`.ply`) → `378,353` B (`.spz` quantized gzip), **`3.7x` ratio** in `13.24 ms` | Full `nianticlabs/spz` v4 (ZSTD) yields higher ratios (~10–18x). |
| **Browser 3D Viewer** (`web_viewer/`) | **PASS (Build)** | `@sparkjsdev/spark@2.4.0` + `three@0.180.0` built in `409 ms` (`tsc && vite build`); 52 ARKit blendshape loop verified | **Finding:** `@sparkjsdev/spark@2.4.0` requires `three >= 0.180.0`; `myned-ai/gsplat-flame-avatar-renderer` is GitHub-only (not on npmjs.org). |
| **FlashAvatar / GAGAvatar 3DGS Training** | **BLOCKED (Local)** | `flashavatar_status: BLOCKED_NO_CUDA_GPU` | Requires NVIDIA CUDA GPU (`gsplat` CUDA kernels). Reproducible script + FLAME 2023 Open guardrails are ready for cloud GPU execution. |

---

## 3. Part B — Voice Cloning & TTS Benchmark (`voice_bench/`)

| Model | License | Mode | Observed Metrics | Notes |
|---|---|---|---|---|
| **`ai4bharat/IndicF5`** (HI + MR, 5 prompts each) | **MIT** | `smoke_harness` (`mps` host) | `cpu_rss_gb: 0.196`, `io_latency_sec: 0.0005–0.0007` | HF license verified `mit`; full GPU RTF/TTFA & MOS require CUDA host + model weights download. |
| **`ResembleAI/chatterbox`** (Original + Turbo 350M, 5 EN prompts) | **MIT** | `smoke_harness` (`mps` host) | `cpu_rss_gb: 0.196–0.197`, `io_latency_sec: 0.0005` | HF license verified `mit`; paralinguistic prompts (`[laugh]`, `[sigh]`) staged. |
| **Lip-Sync Smoke (`lipsync_smoke.py`)** | **Apache-2.0** | Local | `onnxruntime 1.32.0` (`CoreMLExecutionProvider`, `CPUExecutionProvider`) ready for `myned-ai/wav2arkit_cpu` (52 ARKit @ 30 FPS) | `espeak-ng` binary missing locally (`brew install espeak-ng` required for Hindi `--ipa` CLI). |

---

## 4. Part C — Automated License & Dependency Audit (`audit_licenses.py`)

| Target | Scope | Violations | Status |
|---|---|---|---|
| `avatar_poc` (Python) | 20 packages (`pip-licenses`) | 0 | **PASS** |
| `voice_bench` (Python) | 30 packages (`pip-licenses`) | 0 | **PASS** |
| `avatar_poc/web_viewer` (Node) | 84 packages (`license-checker`) | 0 | **PASS** |
| `ai4bharat/IndicF5` (HuggingFace API) | Model card & tags | 0 (`mit`) | **PASS** |
| `ResembleAI/chatterbox` (HuggingFace API) | Model card & tags | 0 (`mit`) | **PASS** |
| `myned-ai/wav2arkit_cpu` (HuggingFace API) | Model card & tags | 0 (`apache-2.0`) | **PASS** |
| Static Guardrails | `FLAME_2023_Open` (`CC-BY-4.0`), `MediaPipe` (`Apache-2.0`) | 0 | **PASS** |

---

## 5. Final Recommendation: **CONDITIONAL GO**

- **License Gate:** **PASS** — Zero non-commercial (`NC`, `CC-BY-NC`, `InsightFace`, `FLAME <2023`, `Inria 3DGS`, `DECA`, `MICA`, `GaussianAvatars`, `SplattingAvatar`) dependencies in Python, Node, or HuggingFace model cards.
- **Proceed to Phase 1 (Consent, Storage & Auth):** **YES** — Phase 1 backend/frontend work does not require CUDA and is unblocked.
- **Before Phase 4/7 GPU Work:**
  1. Run `reconstruct_3dgs.py` (`FlashAvatar` + `FLAME 2023 Open`) and full-weight `IndicF5` / `Chatterbox` RTF/TTFA benchmarks on a **cloud NVIDIA CUDA GPU** (e.g. L4 / A10G / RTX 4090) with real consent-cleared portrait/video/voice samples.
  2. Install `espeak-ng` in the worker/dev environment for Hindi IPA alignment checks.
  3. Upgrade `frontend/` `three` to `>=0.180.0` before integrating `@sparkjsdev/spark@2.4.0` in Phase 7.
