# Personal AI World — Consolidated Project Conversations

> Consolidated notes from the Personal AI World discussions: concept and product direction, architecture and implementation plan, and GitHub research/shortlist (including "Design Personal AI World" follow-up session, 2026-11-27).
> This is a structured consolidation rather than a verbatim transcript.

**Last updated:** 2026-11-27 · [Follow-up ChatGPT conversation](https://chatgpt.com/share/6b086c16-d9ac-83ec-9ea4-c8d8b7cb632f)

---

## 1. Project Concept: Personal AI World

**Personal AI World** is a hybrid, immersive AI experience where a person can create a photorealistic digital representation of a consenting person and interact with it in a virtual environment.

The agent can:
- Use a personalized avatar and voice.
- Build a source-grounded memory from uploaded photos, video, audio, and other permitted content.
- Hold conversations informed by the person's memories and preferences.
- Express emotions and animate its face and body.
- Interact with other people in a relationship- and permission-aware way, as the product evolves.
- Eventually perform autonomous actions in a virtual environment (e.g., walking, resting, interacting with objects), beyond the initial MVP.

### Selected product decisions
| Decision | Selected direction |
|---|---|
| Avatar | Photorealistic |
| Runtime | Hybrid — local rendering, cloud AI/media inference |
| MVP scope | One agent/person |
| Platforms | Web, desktop, mobile |

### MVP boundaries
Focus first on a single agent in a single virtual room:
1. Create/prepare an avatar.
2. Ingest approved personal media.
3. Extract transcripts and grounded memories.
4. Enable memory-aware conversation.
5. Generate voice output.
6. Animate the avatar with speech and facial expressions.
7. Implement consent, privacy, and deletion controls.

**Defer:** multi-agent society, complex autonomous routines (cooking/walking/etc.), and advanced world simulation until the core interaction is reliable.

---

## 2. System Architecture

### Architecture direction

Use a **modular monolith** for the core API initially, with independently deployable AI/media workers for compute-intensive tasks.

- **Frontend:** React + Vite + Three.js (optionally React Three Fiber)
- **Desktop:** Tauri
- **Mobile:** Capacitor
- **Backend:** FastAPI
- **Database:** PostgreSQL + pgvector
- **Queue/cache:** Redis
- **Object storage:** private S3-compatible storage
- **API:** REST for resource operations; WebSockets for streaming conversation/events
- **AI/media processing:** cloud workers, with local rendering in client

### High-level architecture

```mermaid
flowchart TD
    U[Web / Desktop / Mobile Client] --> UI[React UI]
    UI --> W[Three.js World Renderer]
    UI --> API[FastAPI Modular Backend]
    W --> AV[Avatar / Scene / Animation Controllers]

    API --> DB[(PostgreSQL + pgvector)]
    API --> R[(Redis Queue)]
    API --> S[(Private Object Storage)]

    R --> MW[Media Workers]
    R --> RW[Retrieval / Memory Workers]
    R --> VW[Voice Workers]
    R --> AW[Avatar Reconstruction Workers]

    MW --> S
    MW --> DB
    RW --> DB
    VW --> S
    AW --> S

    API --> LLM[LLM / Agent Runtime]
    LLM --> DB
    LLM --> Tools[Allowlisted Agent Actions]
```

### Backend modules
- **Identity & Consent:** identity profile, consent records, permission scope, revocation.
- **Media Intelligence:** upload validation, extraction, transcription, frame processing, attribution.
- **Memory Engine:** extraction, provenance, embedding, retrieval, verification and permissions.
- **Agent Runtime:** conversation orchestration, prompt/context assembly, tool/action control.
- **Voice Engine:** voice profiles, speech generation, streaming/audio handling.
- **Avatar/World Engine:** avatar manifests, environment assets and action/event coordination.

### API approach
REST for CRUD and upload/job management; WebSockets for real-time conversation and agent event streams.

Potential endpoint groups:
- `/v1/agents`
- `/v1/agents/{id}/consents`
- `/v1/agents/{id}/avatar/build`
- `/v1/agents/{id}/avatar/manifest`
- `/v1/uploads/init`
- `/v1/uploads/complete`
- `/v1/media/jobs`
- `/v1/memories/search`
- `/v1/memories`
- `/v1/memories/{id}`
- `/v1/memories/{id}/sources`
- `/v1/conversations`
- `/v1/conversations/{id}/messages`
- Conversation WebSocket
- `/v1/voice/profiles`
- `/v1/voice/generate`
- `/v1/voice/jobs`

### Suggested streamed event types
- Transcript partial/final
- Agent text/audio chunks
- Expression and animation events
- Turn complete
- Errors/status events

---

## 3. Avatar and Virtual World

> **Deep-dive pipeline breakdown:** See [avatar_3d_lipsync_pipeline.md](./avatar_3d_lipsync_pipeline.md) for the complete piece-by-piece engineering spec (capture → FLAME 2023 Open / 3DGS reconstruction → ARKit 52 / Oculus 15 rigging → Hindi + English lip-sync → `.spz`/`.glb` browser delivery) and commercial license guardrails.

### Recommended avatar representation
Use a **rigged textured mesh with facial morph targets** for controllable facial/body animation. Optionally use Gaussian Splatting for highly photorealistic environmental/background elements.

Gaussian Splatting alone is not the preferred primary avatar representation when precise facial/body control is needed. However, Gaussian-based head avatars (via LAM/gsplat-talkinghead) can achieve very high photorealism and may be viable for the talking-head MVP if blendshape rigs are exposed.

### Avatar representation options (trade-offs)

| Approach | Photorealism | Controllability | Browser perf | Recommended use |
|---|---|---|---|---|
| Rigged mesh + morph targets (GLB/VRM) | Medium | High | ✅ Excellent | Body animations, expressions |
| Gaussian Splat avatar (LAM/gsplat) | High | Medium | ⚠️ Improving | Talking-head MVP |
| Neural portrait (LivePortrait) | High (2D) | Medium | ✅ Good | Fallback / quick prototype |
| Gaussian Splat scene/room | Very High | Low (static) | ✅ Good with Spark | Environment background |

### New: Gaussian Splatting for environments
The original [gaussian-splatting](https://github.com/graphdeco-inria/gaussian-splatting) paper (INRIA) enables photorealistic scene reconstruction from photos. Use this for:
- Reconstructing the "room" or "environment" around the avatar
- Creating highly photorealistic backgrounds
- **Not** as the primary avatar representation (limited real-time control)

[Spark](https://github.com/sparkjsdev/spark) provides a browser-compatible Gaussian Splat renderer in the Three.js ecosystem.

### New: Portrait animation alternatives (2D fallback)
- **LivePortrait** (KwaiVGI/LivePortrait, MIT) — Efficient portrait animation; drives a portrait image from a driving video or expression coefficients. Useful as a faster/simpler fallback when 3D reconstruction is too slow.
- **EchoMimic** — Audio-driven portrait animation. Compare quality vs. MuseTalk.

### Frontend controller modules
- `SceneManager`
- `EnvironmentManager`
- `AvatarController`
- `FacialController`
- `LipSyncController`
- `AnimationController`
- `CameraController`
- `PerformanceManager`

### Rendering and performance
- WebGL baseline, optional WebGPU enhancements.
- GLB assets and compressed textures.
- KTX2 and meshopt where appropriate.
- Mobile LODs and adaptive quality.
- Low-end fallback modes.

### Performance goals (targets, not measured results)
- Desktop: target 60 FPS.
- Midrange mobile: target 30 FPS.
- Provide graceful fallback on lower-end devices.

---

## 4. Personal Media Ingestion

### Pipeline
1. Upload and validate media.
2. Record permissions and provenance.
3. Store originals privately.
4. Extract audio from video where needed.
5. Transcribe speech.
6. Extract selected video frames.
7. Perform scene/image analysis as appropriate.
8. Identify speakers and timestamp segments where feasible.
9. Extract candidate memories.
10. Attach provenance and verification status.
11. Embed approved/eligible memory content for retrieval.
12. Process avatar reconstruction as a separate workflow.

### Media and memory provenance
Keep source links and timestamps so memories can be traced back to the material from which they were extracted. Treat extraction as a candidate fact, not automatically as truth.

---

## 5. Memory and Retrieval (RAG)

### Memory categories
- **Semantic:** facts, preferences, stable details.
- **Episodic:** events, experiences, time-bound memories.
- **Conversational:** context and interactions with the agent.

### Memory record should include
- Content and type.
- Source references.
- Source timestamps.
- Confidence/verification state.
- Approval state where needed.
- Access/relationship permissions.
- Created/updated timestamps.
- Embedding and metadata for retrieval.

### Storage and retrieval
- PostgreSQL for canonical structured records.
- pgvector for vector similarity.
- Hybrid retrieval (semantic + keyword/metadata).
- Apply permissions before supplying retrieved content to the model.
- Include source metadata in context where appropriate.
- Do not equate similarity scores with truth.

### Agent behavior
The model should:
- Answer based on evidence when available.
- Acknowledge uncertainty or missing evidence.
- Avoid fabricating memories.
- Respect permissions and relationship-specific access.
- Prefer source-linked evidence over unverified extracted claims.

### Suggested evaluation targets (aspirational, not measured)
| Metric | Suggested target |
|---|---:|
| Memory Recall@5 | ≥85% |
| Source correctness | ≥95% |
| Unsupported factual claims | ≤2% |
| Correctly acknowledging unknowns | ≥95% |

---

## 6. Agent Runtime and Actions

Use a shared LLM runtime with personalized configuration, permitted memories, and authorized voice/avatar profile. Avoid per-person fine-tuning as an MVP dependency.

### Action model
The model emits structured, allowlisted actions rather than arbitrary executable code.

Examples of controlled actions:
- `expression`
- `look_at`
- `animation`
- `focus_object`

Validate action schemas and permissions before execution. Maintain an event log.

### Longer-term autonomous behavior
Potential future features:
- Walking around a room.
- Object interactions.
- Daily routines.
- Rest/sleep states.
- Agent-to-agent interactions.

These should remain out of MVP scope until core conversation, memory and avatar behavior are reliable.

---

## 7. Speech and Voice

### ASR (Speech Recognition)

| Repository | Deployment | Key strengths | Indic support |
|---|---|---|---|
| [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | Edge / mobile | CPU-capable, quantized, offline | Via Whisper multilingual |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Server | 4× faster than openai-whisper, batched inference, streaming | Via Whisper multilingual |
| [IndicConformerASR](https://github.com/AI4Bharat/IndicConformerASR) | Server | 22 Indic languages; better accuracy on Hindi/Marathi | Native |

**Recommendation:** Use `faster-whisper` for server-side STT (high throughput, streaming); use `whisper.cpp` for mobile/offline. Benchmark `IndicConformerASR` on Hindi/Marathi for voice input quality.

### TTS & Voice Cloning

| Repository | License | Indic support | Key capability |
|---|---|---|---|
| [F5-TTS](https://github.com/SWivid/F5-TTS) | MIT | Via IndicF5 fine-tune | Zero-shot cloning via flow-matching; fast; open foundation |
| [IndicF5](https://github.com/AI4Bharat/IndicF5) | MIT (code) | 22 languages native | F5-TTS fine-tuned for Indic; primary Indic voice cloning candidate |
| [CosyVoice](https://github.com/FunAudioLLM/CosyVoice) | Apache 2.0 | Limited | Alibaba; CosyVoice2/3 available; expressive multilingual |
| [OpenVoice](https://github.com/myshell-ai/OpenVoice) | MIT | Cross-lingual transfer | Instant cloning via tone-color transfer; MyShell AI |
| [Chatterbox](https://github.com/resemble-ai/chatterbox) | MIT | English-primary | Resemble AI open-source; expressive; zero-shot |
| [VoxCPM](https://github.com/OpenBMB/VoxCPM) | Verify | Research | Reference-conditioned; benchmark memory requirements |
| [MuseTalk](https://github.com/TMElyralab/MuseTalk) | — | — | Audio-driven 2D talking face; lip-sync reference only |

**Recommendation for MVP:** `IndicF5` as primary TTS for Indian languages. Benchmark `OpenVoice` and `Chatterbox` as alternatives. Run TTS as a cloud worker; stream audio chunks to client.

### Benchmark criteria before selecting
- Language coverage (Hindi, Marathi, Tamil, etc.)
- Speech intelligibility and naturalness (MOS score)
- Identity/voice similarity (where authorized)
- Latency and streaming support (chunked audio)
- GPU/CPU requirements and memory footprint
- License: code + model weights + training data rights
- Commercial use restrictions

---

## 8. Consent, Privacy, Security and Governance

This project handles highly sensitive identity, media, voice and memory data. Consent and privacy controls must be core functionality—not an afterthought.

### Requirements
- Obtain clear consent for likeness, voice and simulated interaction.
- Separate consent for avatar/visual likeness and voice reproduction.
- Define consent scope and permitted uses.
- Support revocation.
- Support deletion and data export.
- Maintain audit logs.
- Keep source media private and access-controlled.
- Prevent cross-tenant access.
- Enforce permissions during memory retrieval and action execution.
- Clearly disclose that an interaction is an AI simulation.
- Avoid representing generated memories as verified facts without evidence.
- Use appropriate legal review for applicable Indian data protection and other relevant law.

### Data architecture protections
- Private object storage.
- Authorization and tenant isolation.
- PostgreSQL row-level security where appropriate.
- Secure access to media and derived artifacts.
- Provenance and model/version logging.
- Deletion workflow covering originals and derived data (including embeddings, transcripts, caches and artifacts).

---

## 9. Database Entities

Potential initial schema:
- `workspaces`
- `users`
- `memberships`
- `agents`
- `agent_consents`
- `media_assets`
- `transcript_segments`
- `memories`
- `memory_sources`
- `memory_embeddings`
- `relationships`
- `voice_profiles`
- `avatar_versions`
- `conversations`
- `messages`
- `action_events`
- `audit_logs`

Design for permission enforcement, source provenance, model/version traceability, deletion and tenant isolation from the beginning.

---

## 10. Infrastructure and Development

### Initial local development
Docker Compose with:
- PostgreSQL + pgvector
- Redis
- MinIO (S3-compatible local storage)

### Production direction
- Managed database and private storage where practical.
- Separate GPU workers for AI/media processing.
- Keep the core API and workers independently deployable.
- Begin with Redis-backed jobs.
- Consider Temporal when workflows become sufficiently long-running/reliable-critical.
- Kafka is not a starting requirement.

### Cost-conscious development
Favor free/low-cost development infrastructure and benchmark on accessible compute before committing to expensive GPU services. Use modular workers so providers can be swapped.

---

## 11. Evaluation and QA

### Media processing
- ASR WER/CER.
- Speaker attribution accuracy.
- Timestamp accuracy.
- Language accuracy.
- Frame/scene extraction quality.

### Memory and conversation
- Recall@K.
- Evidence/source accuracy.
- Hallucination rate.
- Unknown-answer behavior.
- Permission enforcement.
- Retrieval latency.

### Voice
- Naturalness.
- Authorized speaker similarity.
- Language intelligibility.
- Latency.
- Streaming reliability.

### Avatar and rendering
- Identity consistency.
- Expression quality.
- Lip-sync quality.
- Frame rate.
- Asset load time.
- Device compatibility and fallback quality.

---

## 12. Milestones and Implementation Plan

> **Full Milestone Spec:** See [milestone.md](./milestone.md) for the complete 8-phase engineering roadmap (including commercial-license gates, Track A rigged mesh + 2D fallback, Track B 3DGS + `.spz`, Hindi/English lip-sync, and exit criteria).

A suggested 12–14 week plan:

| Phase | Weeks | Focus |
|---|---|---|
| 1 | Week 1 | Avatar reconstruction feasibility; capture protocol; ingestion proof of concept |
| 2 | Weeks 2–3 | Client, backend, database, storage, upload flow |
| 3 | Weeks 4–5 | Media ingestion, ASR, extraction and provenance |
| 4 | Weeks 6–7 | Memory extraction, hybrid retrieval and grounded RAG |
| 5 | Week 8 | Agent runtime and controlled actions |
| 6 | Week 9 | TTS and voice profile integration |
| 7 | Weeks 10–11 | Avatar rendering, expressions and lip sync |
| 8 | Week 12 | Room/world integration and app polish |
| 9 | Weeks 13–14 | QA, security, performance, deletion and release |

Avatar reconstruction feasibility should be investigated in **Week 1**, rather than postponed.

### First backlog items
- **PAW-001:** Avatar reconstruction proof of concept.
- **PAW-002:** Three.js rendering, avatar morphs and audio.
- **PAW-003:** Media ingestion and processing pipeline.
- **PAW-004:** RAG/memory-based conversation.
- **PAW-005:** Reference TTS integration and benchmarking.

---

## 13. GitHub Repository Research

> See [github_research.md](./github_research.md) for the full updated shortlist (33 repositories across all categories).

### Avatar and 3D reconstruction
1. [LAM — Large Avatar Model](https://github.com/lam-avatar/lam) — avatar research; verify code, model and asset licensing before use.
2. [gsplat-talkinghead](https://github.com/NavodPeiris/gsplat-talkinghead) — Gaussian-splat talking-head research.
3. [DECA](https://github.com/yfeng95/DECA) — facial reconstruction research.
4. [Stable Fast 3D](https://github.com/Stability-AI/stable-fast-3d) — image-to-3D asset generation.
5. [Spark](https://github.com/sparkjsdev/spark) — Gaussian-splat ecosystem/renderer.
6. [gaussian-splatting](https://github.com/graphdeco-inria/gaussian-splatting) *(new)* — Original 3DGS INRIA implementation; reference for scene reconstruction.
7. [LivePortrait](https://github.com/KwaiVGI/LivePortrait) *(new)* — Efficient portrait animation (MIT); 2D fallback option.
8. [EchoMimic](https://github.com/BadToBest/EchoMimic) *(new)* — Audio-driven portrait animation; compare vs MuseTalk.
9. [mobile-gs](https://github.com/xiaobiaodu/mobile-gs) *(new)* — Mobile real-time Gaussian Splatting; relevant for mobile performance.
10. [realtime-avatar](https://github.com/ath92/realtime-avatar) *(new)* — Browser Gaussian head avatar with WebGL2 + blendshape + audio adapters.

### Three.js runtime
6. [Three.js](https://github.com/mrdoob/three.js) — 3D rendering foundation.
7. [React Three Fiber](https://github.com/pmndrs/react-three-fiber) — React renderer for Three.js.
8. [three-vrm](https://github.com/pixiv/three-vrm) — VRM avatar support.
9. [TalkingHead](https://github.com/met4citizen/TalkingHead) — JavaScript talking avatar/lip-sync library.
10. [threejs-talking-avatar](https://github.com/majidmanzarpour/threejs-talking-avatar) — Three.js/WebGPU avatar prototype; check the repository and model terms.

### Speech
11. [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
12. [faster-whisper](https://github.com/SYSTRAN/faster-whisper) *(new)* — 4× faster server-side ASR; preferred for backend STT with batched inference and streaming.
13. [IndicConformerASR](https://github.com/AI4Bharat/IndicConformerASR)
14. [F5-TTS](https://github.com/SWivid/F5-TTS) *(new)* — MIT-licensed zero-shot voice cloning foundation model; basis for IndicF5.
15. [VoxCPM](https://github.com/OpenBMB/VoxCPM)
16. [IndicF5](https://github.com/AI4Bharat/IndicF5)
17. [CosyVoice](https://github.com/FunAudioLLM/CosyVoice) *(new)* — Apache 2.0; Alibaba multilingual TTS with voice cloning (CosyVoice2/3).
18. [OpenVoice](https://github.com/myshell-ai/OpenVoice) *(new)* — MIT; instant voice cloning via tone-color transfer.
19. [Chatterbox](https://github.com/resemble-ai/chatterbox) *(new)* — MIT; Resemble AI open-source expressive TTS.
20. [MuseTalk](https://github.com/TMElyralab/MuseTalk)
21. [indic-parler-tts](https://huggingface.co/ai4bharat/indic-parler-tts) *(new)* — AI4Bharat Parler-TTS Indic model; alternative to IndicF5.

### Memory, agents and orchestration
16. [pgvector](https://github.com/pgvector/pgvector) — vector search in PostgreSQL.
17. [LangGraph](https://github.com/langchain-ai/langgraph) — graph-based agent orchestration.
18. [Temporal Python SDK](https://github.com/temporalio/sdk-python) — durable workflow orchestration.
19. [Generative Agents](https://github.com/joonspk-research/generative_agents) — research reference for simulated agents.

### Additional repositories and research references
- [ath92/realtime-avatar](https://github.com/ath92/realtime-avatar) — browser-based Gaussian head avatar with WebGL2 splatting, blendshape rig and audio/agent adapters. The scaffold and bundled avatar asset may have different licenses; replace or separately license assets.
- [WestonGFX/waifu-rt3d](https://github.com/WestonGFX/waifu-rt3d) — FastAPI/Three.js companion-oriented project; useful as an architecture reference.
- [awesome_talking_head](https://github.com/congvmit/awesome_talking_head) — talking-head research collection.
- [Avatar engines catalog](https://github.com/nirholas/three.ws/blob/main/docs/avatar-engines.md) — catalog/reference for avatar engines and licensing.
- [modular-3dgs-avatar-pipeline](https://github.com/sirawee-lee/modular-3dgs-avatar-pipeline) — modular Gaussian avatar research; verify current repository, maturity and license before depending on it.

> Verify repository availability, commit activity, model/asset licenses, commercial-use restrictions and dependencies before integrating. A permissive code license does not necessarily cover pretrained weights, sample avatars or third-party assets.

### Suggested initial repository investigation order
1. `gsplat-talkinghead` — reconstruction/talking-head feasibility.
2. Three.js — foundational rendering.
3. TalkingHead — lip-sync/animation prototype and integration study.
4. `faster-whisper` — server-side ASR with batch/streaming support.
5. `F5-TTS` + `IndicF5` — voice synthesis and Indic voice cloning.
6. `OpenVoice` / `Chatterbox` — benchmark alternatives for voice cloning quality.
7. Generative Agents — memory and behavior research reference.

---

## 16. New Technologies from Follow-up Research (2026-11-27)

> Source: [ChatGPT — Design Personal AI World](https://chatgpt.com/share/6b086c16-d9ac-83ec-9ea4-c8d8b7cb632f)

### 16.1 ASR: faster-whisper

[SYSTRAN/faster-whisper](https://github.com/SYSTRAN/faster-whisper) is a reimplementation of Whisper using CTranslate2, a fast inference engine. Key properties:

- **Speed:** 4× faster than openai-whisper with less memory usage
- **Batched inference:** processes multiple audio segments simultaneously
- **Streaming:** supports real-time partial transcription
- **Quantization:** supports int8/float16 for reduced memory footprint
- **Language support:** all Whisper languages including Hindi
- **License:** MIT

**Integration:** Use as the primary server-side ASR. `whisper.cpp` remains the edge/mobile candidate. Benchmark `IndicConformerASR` on Hindi/Marathi before deciding between faster-whisper and IndicConformer for Indian-language-primary experiences.

### 16.2 TTS: F5-TTS & IndicF5

[SWivid/F5-TTS](https://github.com/SWivid/F5-TTS) uses flow-matching (rectified flows) for zero-shot voice cloning. It is the upstream architecture that [IndicF5](https://github.com/AI4Bharat/IndicF5) fine-tunes from.

- **Zero-shot cloning:** clone a voice from a short reference clip (3–10 s)
- **Flow-matching architecture:** faster inference than diffusion-based models
- **Licenses:** F5-TTS code is **MIT**, but ⚠️ **official F5-TTS weights are CC-BY-NC-4.0 (non-commercial only)**. By contrast, **IndicF5 code + weights are MIT ✅** (commercial-safe), trained on 1,417 hours across 11 core Indian languages.
- **arXiv:** [2407.11174](https://arxiv.org/abs/2407.11174)

**Integration:** Use `IndicF5` (MIT weights) as the primary voice engine for Indian languages. Do not ship F5-TTS official weights commercially without retraining on permissive data; for English commercial TTS, benchmark `Chatterbox` (MIT).

### 16.3 TTS: OpenVoice

[myshell-ai/OpenVoice](https://github.com/myshell-ai/OpenVoice) achieves instant voice cloning via a "tone color convertor" that transfers voice timbre while keeping the base TTS speaker's prosody. Key properties:

- **Instant cloning:** no fine-tuning required; extract from a short clip
- **Cross-lingual:** separate base TTS voice from cloned timbre; works across languages
- **License:** MIT
- **Limitation:** Base TTS quality depends on the underlying TTS engine

**Integration:** Potential alternative to F5-TTS when low-latency cross-lingual cloning is needed. Benchmark against IndicF5 for Indic language output quality.

### 16.4 TTS: Chatterbox (Resemble AI)

[resemble-ai/chatterbox](https://github.com/resemble-ai/chatterbox) is Resemble AI's open-source TTS with zero-shot voice cloning and expressive speech synthesis. Key properties:

- **Zero-shot cloning:** reference audio → cloned voice
- **Expressiveness:** prosody and emotion control
- **License:** MIT (code); verify model weights license
- **Language:** English-primary; verify Indic support

**Integration:** Strong English-language alternative to F5-TTS. Benchmark for naturalness and latency before choosing.

### 16.5 TTS: CosyVoice (Alibaba)

[FunAudioLLM/CosyVoice](https://github.com/FunAudioLLM/CosyVoice) is Alibaba's multilingual TTS framework. CosyVoice2 (and CosyVoice3 on HuggingFace) includes voice cloning, instruction-based style control, and multilingual output. Key properties:

- **Versions:** CosyVoice → CosyVoice2 → CosyVoice3 (latest)
- **License:** Apache 2.0
- **Multilingual:** Chinese-primary; check Indic language support in newer versions
- **Instruction control:** "speak faster", "sound excited" via natural language prompts

**Integration:** Evaluate CosyVoice3 for multilingual support. If Hindi/Indic quality is insufficient, prefer IndicF5.

### 16.6 Avatar: LivePortrait

[KwaiVGI/LivePortrait](https://github.com/KwaiVGI/LivePortrait) from Kuaishou animates a portrait image using driving signals (video or expression coefficients). Key properties:

- **Speed:** very fast inference; suitable for real-time animation
- **Input:** single portrait photo + driving video/expression
- **Output:** animated 2D portrait video
- **License:** MIT
- **Use case:** 2D avatar fallback when 3D reconstruction is too slow or not yet ready

**Integration:** Use as a development shortcut and prototype fallback while 3D reconstruction is being built. Not a replacement for the full 3D avatar in production.

### 16.7 Avatar: EchoMimic

[BadToBest/EchoMimic](https://github.com/BadToBest/EchoMimic) generates talking-head video from an audio input. Compare with MuseTalk for quality and latency.

**Integration:** Benchmark against MuseTalk as a 2D talking-head reference implementation.

### 16.8 Gaussian Splatting: INRIA Reference vs. Commercial Stack

[graphdeco-inria/gaussian-splatting](https://github.com/graphdeco-inria/gaussian-splatting) is the original 3D Gaussian Splatting paper code (Kerbl et al., SIGGRAPH 2023), but it carries a 🚫 **custom non-commercial license** and cannot be used in commercial products.

- **Commercial training alternative:** [nerfstudio-project/gsplat](https://github.com/nerfstudio-project/gsplat) (**Apache 2.0** ✅) for reconstructing rooms/environments from calibrated photos into `.ply`/`.spz` files.
- **Browser rendering:** Three.js `WebGPURenderer` (native `.ply`/`.spz`/`.splat` support, ~2ms frame time for 6M+ splats), [mkkellogg/GaussianSplats3D](https://github.com/mkkellogg/GaussianSplats3D) (**MIT** ✅), or [Spark](https://github.com/sparkjsdev/spark) (**MIT** ✅).

### 16.9 Mobile Gaussian Splatting

[mobile-gs](https://github.com/xiaobiaodu/mobile-gs) (CVPR 2025) achieves real-time 3DGS rendering on mobile devices with hardware-aware optimization. Relevant for:

- Mobile performance targets (30 FPS on midrange mobile)
- Understanding compression/LOD strategies for splat assets

---

## 17. Voice Selection Decision Framework

Given the project's India-first focus, use this decision tree:

```
Is the target language Indian (Hindi/Marathi/Tamil/Telugu/etc.)?
  YES → Start with IndicF5 (AI4Bharat, F5-TTS based, 22 Indic languages)
       → Fallback: indic-parler-tts (AI4Bharat)
       → Compare: OpenVoice cross-lingual transfer

  NO (English) → Benchmark: Chatterbox vs F5-TTS vs CosyVoice
              → Select by: MOS score + latency + streaming reliability
```

**ASR decision:**
```
Server-side (high throughput) → faster-whisper (4× speed, batch/stream)
Mobile/offline/edge           → whisper.cpp (CPU capable, quantized)
Indic languages primarily     → Benchmark IndicConformerASR vs faster-whisper
                                on target language WER
```

---

## 14. Product Differentiation

Potential differentiation:
- **Verifiable personal memory:** answers can be connected to the underlying media and evidence.
- **Identity-consistent interaction:** voice, avatar, conversational context and memory work together.
- **Permission-aware relationships:** access and behavior can differ by relationship and authorization.
- **Embodied interaction:** eventually, agents can interact with objects and environments.
- **Hybrid platform:** local immersive rendering with cloud AI inference, adaptable to desktop/mobile.

The initial MVP should prove the central loop: **media → grounded memory → conversation → personalized voice → animated avatar**, while preserving consent and evidence traceability.

---

## 15. Immediate Next Steps

1. Build a reconstruction/animation feasibility prototype and decide the avatar asset format.
2. Create a capture and consent protocol for the source person.
3. Set up the React + Three.js frontend and FastAPI modular backend.
4. Set up PostgreSQL/pgvector, Redis and private object storage.
5. Implement upload, transcription and provenance.
6. Implement memory extraction and source-grounded retrieval.
7. Integrate the conversational runtime and allowlisted actions.
8. Benchmark voice models and integrate one.
9. Implement avatar facial animation and lip sync.
10. Test permission enforcement, deletion, performance and device fallbacks.

