# Personal AI World — Phased Roadmap & Milestones

**Consolidated Spec:** [personal_ai_world_consolidated.md](./personal_ai_world_consolidated.md)  
**3D Avatar & Lip-Sync Pipeline:** [avatar_3d_lipsync_pipeline.md](./avatar_3d_lipsync_pipeline.md)  
**Tech & License Research:** [personal_ai_world_tech_research.md](./personal_ai_world_tech_research.md)  
**Repository Shortlist:** [github_research.md](./github_research.md)  
**Target Stack:** FastAPI + PostgreSQL (`pgvector`) + Redis/Temporal + S3/MinIO + Python GPU Workers | React + Vite + Three.js / React Three Fiber (`WebGL2` / `WebGPURenderer`) + Tauri (Desktop, 60 FPS) + Capacitor (Mobile, 30 FPS)

---

## Roadmap Overview

```mermaid
flowchart LR
    P0["Phase 0: Foundation & License Gate"] --> P1["Phase 1: Consent, Storage & Auth"]
    P1 --> P2["Phase 2: Media Ingestion & ASR"]
    P2 --> P3["Phase 3: Grounded Memory (RAG)"]
    P3 --> P4["Phase 4: Voice Engine (Indic + EN)"]
    P4 --> P5["Phase 5: Avatar Track A (VRM + 2D Fallback)"]
    P5 --> P6["Phase 6: Hindi & EN Lip-Sync + Micro-Expressions"]
    P6 --> P7["Phase 7: Avatar Track B (3DGS + .spz)"]
    P7 --> P8["Phase 8: Room World, QA & Release"]
```

### Guiding Engineering Invariants
1. **Strict Commercial License Compliance:** Never ship non-commercial assets or weights—use **FLAME 2023 Open (`CC-BY-4.0`)** (never FLAME 2017–2020), **`IndicF5` (`MIT` weights)** (never official `F5-TTS` `CC-BY-NC-4.0` weights), **`gsplat` (`Apache-2.0`)** / **`Spark` (`MIT`)** / **`GaussianSplats3D` (`MIT`)** (never INRIA `gaussian-splatting`), and **MediaPipe (`Apache-2.0`)** (never `InsightFace buffalo_l` in `LivePortrait`).
2. **Consent-First & Revocable Likeness:** Separate, revocable consent records for visual likeness, voice reproduction, and memory access; full cascade deletion across originals, transcripts, embeddings, and avatar bundles.
3. **Evidence-Grounded Memory:** Every extracted memory links to source media + timestamp provenance; permissions are enforced **before** RAG context enters the LLM.
4. **Controlled Agent Actions Only:** LLM emits allowlisted structured actions (`expression`, `look_at`, `animation`, `focus_object`), validated by deterministic backend schemas.
5. **Dual-Track Avatar Delivery:** Ship a controllable rigged mesh / 2D fallback first (Track A), then layer photorealistic FLAME-bound 3DGS (Track B) behind adaptive `PerformanceManager` tiers.

---

## Phase 0 — Platform Foundation, Monorepo & License/Feasibility Gate (Week 1)

**Goal:** Establish the modular FastAPI + React/Three.js monorepo, local Docker stack, and verify commercial-safe 3D reconstruction & voice feasibility before committing to heavy build-out.

### Milestones & Deliverables
- **0.1 Monorepo & Local Dev Stack**
  - Backend (`apps/api`, `apps/worker`): FastAPI with Pydantic v2, structured logging, health endpoints, Redis job queue (Temporal-ready interfaces).
  - Frontend (`apps/web`): React + Vite + Three.js + React Three Fiber shell, wired for Tauri (desktop) and Capacitor (mobile) targets.
  - Docker Compose: PostgreSQL + `pgvector`, Redis, MinIO (S3-compatible private storage).
- **0.2 Week-1 Feasibility & License Gate**
  - Verify **FLAME 2023 Open (`CC-BY-4.0`)** + **`FlashAvatar` (`MIT` code)** / **`gsplat-flame-avatar-renderer` (`MIT`)** on 1 test photo and 1 test video.
  - Benchmark **`IndicF5` (`MIT`)** on Hindi/Marathi and **`Chatterbox` (`MIT`)** on English; confirm zero non-commercial dependencies in the build graph.

### Exit Criteria
- [ ] `docker compose up` boots FastAPI, PostgreSQL/pgvector, Redis, MinIO, and Vite/R3F client.
- [ ] Commercial license audit passes for all P0 model weights and preprocessing dependencies (MediaPipe, FLAME 2023 Open, IndicF5).

---

## Phase 1 — Identity, Consent, Tenant Isolation & Upload Pipeline (Weeks 2–3)

**Goal:** Implement workspaces, multi-tenant data isolation, granular likeness/voice consent, and private media upload/deletion flows.

### Milestones & Deliverables
- **1.1 Core PostgreSQL Schema & Row-Level Isolation**
  - Tables: `workspaces`, `users`, `memberships`, `agents`, `agent_consents`, `relationships`, `media_assets`, `audit_logs`.
  - Strict `workspace_id` scoping on every repository query + private S3/MinIO signed URLs.
- **1.2 Granular Consent & Cascade Deletion**
  - Separate consent flags for visual avatar reconstruction, voice cloning, and memory ingestion, with scope/revocation timestamps.
  - Hard-delete job purging originals in MinIO, derived frames, transcripts, `pgvector` embeddings, and cached avatar/voice artifacts.
- **1.3 Presigned Upload & Media Validation**
  - Endpoints: `POST /v1/uploads/init`, `POST /v1/uploads/complete`, `GET /v1/media/jobs`.
  - Validate file types/sizes, run MediaPipe (`Apache-2.0`) face/landmark check & lighting quality gate on uploaded photos/videos before GPU queueing.

### Exit Criteria
- [ ] Cross-workspace isolation tests pass (Workspace A cannot access Workspace B media/memories).
- [ ] Revoking consent immediately blocks avatar/voice endpoints and triggers full cascade deletion.

---

## Phase 2 — Media Intelligence, Transcription & Provenance (Weeks 4–5)

**Goal:** Extract timestamped speech transcripts, speaker attributions, and visual keyframes from approved user media.

### Milestones & Deliverables
- **2.1 Server-Side & Edge ASR Integration**
  - GPU Worker: **`faster-whisper`** (`MIT`, CTranslate2, `int8`/`fp16`, Silero VAD + WhisperX word timestamps).
  - Indic Benchmark: Evaluate **`IndicConformerASR`** (`MIT`) vs. `faster-whisper` on Hindi/Marathi WER.
  - Desktop Reference (Tauri): Study **`OpenWhispr`** (`MIT`) patterns (`whisper.cpp` + `sherpa-onnx` + `whisper-vad-model` + `meeting-aec-helper` for echo cancellation during live avatar speech).
- **2.2 Frame Extraction & Media Provenance**
  - `ffmpeg` audio extraction (16 kHz mono PCM) and scene/keyframe sampling.
  - Persist `transcript_segments` with source `media_asset_id`, `start_ms`, `end_ms`, `speaker_label`, and `language`.

### Exit Criteria
- [ ] Uploaded audio/video produces accurate word-level `transcript_segments` linked to `media_asset_id`.
- [ ] Benchmark report settles primary Hindi/English ASR choice (`faster-whisper` vs. `IndicConformerASR`).

---

## Phase 3 — Grounded Memory Engine (RAG) & Agent Runtime (Weeks 6–7)

**Goal:** Build source-grounded semantic/episodic memory retrieval and the streaming conversational agent runtime with allowlisted actions.

### Milestones & Deliverables
- **3.1 Memory Extraction & `pgvector` Hybrid Retrieval**
  - Tables: `memories` (`semantic`, `episodic`, `conversational`), `memory_sources`, `memory_embeddings`.
  - Hybrid search (vector similarity + keyword/metadata filtering) with **permission/relationship filtering applied before LLM context assembly**.
- **3.2 Grounded Agent Runtime & Allowlisted Actions**
  - Shared LLM runtime (no per-person fine-tuning required for MVP) with strict source-citation rules and explicit unknown-acknowledgment.
  - Streaming WebSocket (`WS /v1/conversations/{id}/stream`) emitting text chunks and validated allowlisted actions (`expression`, `look_at`, `animation`, `focus_object`).
- **3.3 RAG Evaluation Suite**
  - Automated evals targeting Recall@5 ≥ 85%, Source correctness ≥ 95%, Unsupported claims ≤ 2%, and strict permission enforcement.

### Exit Criteria
- [ ] Agent answers memory queries with verifiable `memory_sources` and refuses/acknowledges missing evidence without fabricating facts.
- [ ] Disallowed or unauthorized memories never appear in prompts or responses.

---

## Phase 4 — Voice Engine: IndicF5 & Chatterbox TTS (Week 8)

**Goal:** Deliver low-latency, consent-verified voice synthesis and zero-shot voice cloning for Indian languages and English.

### Milestones & Deliverables
- **4.1 Voice Profile & Cloning Worker**
  - Endpoints: `POST /v1/voice/profiles`, `POST /v1/voice/generate`, `GET /v1/voice/jobs`.
  - **Indic Primary:** **`IndicF5`** (`MIT` code + weights) for 11 core Indian languages with zero-shot reference cloning.
  - **English Primary:** **`Chatterbox` / `Chatterbox Turbo`** (`MIT`) for expressive English speech; evaluate `indic-parler-tts` (`Apache-2.0`) for style control.
- **4.2 Streaming Audio Delivery**
  - Stream synthesized PCM/Opus chunks over `WS /v1/conversations/{id}/stream` with latency & MOS benchmarks logged per language.

### Exit Criteria
- [ ] End-to-end voice turn (ASR → RAG/LLM → TTS audio chunk stream) achieves conversational latency targets on GPU worker.
- [ ] Voice generation is strictly gated on verified voice consent.

---

## Phase 5 — Avatar Track A: Rigged Mesh (VRM/GLB) & 2D Fallback (Weeks 9–10)

**Goal:** Ship a reliable, controllable 3D rigged-mesh avatar runtime in Three.js/R3F plus a 2D photorealistic fallback while 3DGS matures.

### Milestones & Deliverables
- **5.1 Three.js / React Three Fiber Controller Architecture**
  - Implement modular frontend controllers: `SceneManager`, `EnvironmentManager`, `AvatarController`, `FacialController`, `LipSyncController`, `AnimationController`, `CameraController`, `PerformanceManager`.
  - Integrate **`@pixiv/three-vrm`** (`MIT`) and **`TalkingHead`** (`MIT`) using Draco + KTX2 + meshopt compressed `.glb`/`.vrm` assets.
- **5.2 2D Photorealistic Fallback (`LivePortrait`)**
  - Deploy **`KwaiVGI/LivePortrait`** (`MIT`) with **MediaPipe (`Apache-2.0`)** (InsightFace removed) via ONNX/TensorRT (`FasterLivePortrait`) for 30+ FPS fallback on low-end devices or un-rigged portraits.

### Exit Criteria
- [ ] Rigged `.glb`/`.vrm` avatar loads cleanly in Web, Tauri, and Capacitor with adaptive `PerformanceManager` presets.
- [ ] `LivePortrait` fallback renders from a single user photo without any non-commercial InsightFace dependency.

---

## Phase 6 — Hindi + English Lip-Sync & Micro-Expressions (Week 11)

**Goal:** Achieve natural, multi-lingual lip-sync and lifelike facial/body animation across speech and idle states.

### Milestones & Deliverables
- **6.1 Dual-Path Lip-Sync Pipeline**
  - **Path A (Zero-Latency Acoustic):** **`HeadAudio`** (`MIT`) MFCC `AudioWorklet` driving Oculus 15 visemes directly from streamed audio, layered with **`wav2arkit_cpu`** (`Apache-2.0` ONNX, 30 FPS) for expressive ARKit 52 blendshapes.
  - **Path B (Hindi Precision Alignment):** `eSpeak-NG -v hi --ipa` / `IndicMFA` + `WhisperX` word/phoneme alignment → **Devanagari IPA-to-Oculus-15 viseme mapper** streamed via `viseme.frames` to `TalkingHead.speakAudio()`.
- **6.2 Micro-Expressions, Gaze & Body Idle**
  - Procedural blinking (2.5–5s randomized curve), eye micro-saccades, clamped `vrm.lookAt` tracking, `.vrma`/Mixamo idle animations, and spring-bone physics driven by LLM `expression`/`animation` events.

### Exit Criteria
- [ ] Hindi (`IndicF5`) and English (`Chatterbox`) speech produce synchronized mouth shapes without dead-eye stiffness.
- [ ] Head pose, blinking, and idle animations blend smoothly with speech visemes.

---

## Phase 7 — Avatar Track B: Photorealistic 3DGS & `.spz` Delivery (Weeks 12–13)

**Goal:** Upgrade from rigged mesh to photorealistic FLAME-bound 3D Gaussian Splatting avatars compressed for web, desktop, and mobile.

### Milestones & Deliverables
- **7.1 Image / Video → FLAME-Bound 3DGS GPU Worker**
  - Endpoints: `POST /v1/agents/{id}/avatar/build`, `GET /v1/agents/{id}/avatar/manifest`.
  - Reconstruct canonical 3DGS head from single photo (`GAGAvatar` + FLAME 2023 Open) or 1–3 min monocular video (`FlashAvatar` `MIT` + FLAME 2023 Open `CC-BY-4.0`).
  - Bind Gaussians to FLAME triangle frames ($\mu = \mathbf{R}_t \mu_l + T$) and export ARKit-52-mapped avatar bundle.
- **7.2 `.spz` Compression & Browser Splat Rendering**
  - Compress splats to **`.spz`** (`nianticlabs/spz`, `MIT`, ~10–18× smaller than `.ply`).
  - Render via **`sparkjsdev/spark`** (`MIT`) on WebGL2 and Three.js **`WebGPURenderer`** (32-bit GPU radix sort) on supported desktop/Tauri clients; implement Mobile-GS pruning/LODs for 30 FPS Capacitor targets.

### Exit Criteria
- [ ] User-uploaded photo or 1–3 min video produces a downloadable `.spz` + FLAME-rigged avatar manifest.
- [ ] Desktop (Tauri) sustains **60 FPS** and midrange mobile (Capacitor) sustains **30 FPS** with graceful fallback to Tier 2 (`.glb`) or Tier 3 (`LivePortrait`).

---

## Phase 8 — Virtual Room World, Security Hardening & MVP Release (Week 14)

**Goal:** Assemble the single-room photorealistic environment, complete security/privacy verification, and ship the MVP.

### Milestones & Deliverables
- **8.1 Photorealistic Room & Scene Integration**
  - Reconstruct environment/room using **`gsplat`** (`Apache-2.0`) → `.spz` rendered via `Spark` / `GaussianSplats3D` (`MIT`), with static room props optionally generated via `TRELLIS` (`MIT`).
  - AI simulation disclosure UI badge, camera presets, and object focus interactions.
- **8.2 End-to-End QA, Performance & Privacy Audit**
  - Verify end-to-end loop: **Media Upload → Grounded Memory → Conversation → Personalized Voice → Lip-Synced 3D Avatar**.
  - Verify full consent revocation + deletion, WebSocket reconnects, Core Web Vitals / FPS targets, and final third-party license attribution file.

### Exit Criteria
- [ ] Full MVP loop runs end-to-end on Web, Tauri (Desktop), and Capacitor (Mobile).
- [ ] Security, privacy, consent revocation, and commercial-license compliance audits pass 100%.

---

## Deferred Post-MVP (V2+)
- Multi-agent room interactions & autonomous daily routines (`Generative Agents` reflection/planning loops).
- Complex body locomotion (walking, sitting, object manipulation).
- On-device desktop voice input & AEC integration in Tauri (`OpenWhispr`-style `whisper.cpp` + `sherpa-onnx` + `meeting-aec-helper`).
