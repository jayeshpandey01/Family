# GitHub Repository Shortlist — Personal AI World
> Updated: 2026-11-27 · Sources: Initial ChatGPT research session + "Design Personal AI World" follow-up conversation (chatgpt.com/share/6b086c16-d9ac-83ec-9ea4-c8d8b7cb632f)

Repositories are organized by architectural component. Priorities are P0 (MVP critical), P1 (high value), Research (reference/study), and Later.

---

## 1. Photorealistic Avatars & 3D Reconstruction
**Priority: P0 — highest technical risk**

| # | Repository | Priority | Notes |
|---|---|---|---|
| 1 | [LAM — Large Avatar Model](https://github.com/lam-avatar/lam) | P0 | Animatable Gaussian head avatar reconstruction; verify model/asset license separately from code license |
| 2 | [gsplat-talkinghead](https://github.com/NavodPeiris/gsplat-talkinghead) | P0 | LAM + Three.js talking-head integration; most directly relevant audio-to-expression pipeline in browser |
| 3 | [DECA](https://github.com/yfeng95/DECA) | Research | 3D face reconstruction and expression modeling; useful for facial geometry/identity research |
| 4 | [Stable Fast 3D](https://github.com/Stability-AI/stable-fast-3d) | Research | Image-to-3D reconstruction; investigate for intermediate asset pipeline, not final human recon |
| 5 | [Spark](https://github.com/sparkjsdev/spark) | P0 | Gaussian Splat renderer in Three.js ecosystem; test photorealistic room + compatible avatar |
| 6 | [gaussian-splatting](https://github.com/graphdeco-inria/gaussian-splatting) | Research | 🚫 **Non-commercial license only** (INRIA). Reference for algorithm; use `gsplat` (Apache 2.0) for commercial training |
| 6b | [gsplat](https://github.com/nerfstudio-project/gsplat) | P0 | **Apache 2.0** ✅ — Commercial-safe 3DGS training library (Nerfstudio); drop-in replacement for INRIA training |
| 6c | [GaussianSplats3D](https://github.com/mkkellogg/GaussianSplats3D) | P0 | **MIT** ✅ — Three.js-based 3DGS browser renderer |
| 7 | [GaussianAvatar](https://github.com/CherryRayee/GaussianAvatar) | Research | Gaussian-based avatar animation; study for rigging/animation compatibility |
| 8 | [LivePortrait](https://github.com/KwaiVGI/LivePortrait) | P1 | Efficient portrait animation from Kuaishou; MIT licensed; useful for 2D portrait fallback or expression transfer |
| 9 | [EchoMimic](https://github.com/BadToBest/EchoMimic) | Research | Audio-driven portrait animation; compare with MuseTalk for 2D talking-head quality |
| 10 | [mobile-gs](https://github.com/xiaobiaodu/mobile-gs) | Research | Real-time Gaussian Splatting on mobile devices (CVPR 2025 paper); relevant for mobile performance targets |
| 11 | [realtime-avatar](https://github.com/ath92/realtime-avatar) | P1 | Browser-based Gaussian head avatar with WebGL2 splatting + blendshape rig + audio adapters; check asset license separately |
| 12 | [modular-3dgs-avatar-pipeline](https://github.com/sirawee-lee/modular-3dgs-avatar-pipeline) | Research | Modular Gaussian avatar research pipeline; verify maturity and license |

---

## 2. Three.js Avatar Runtime
**Priority: P0 — application rendering**

| # | Repository | Priority | Notes |
|---|---|---|---|
| 13 | [Three.js](https://github.com/mrdoob/three.js) | P0 | Primary scene renderer; builds room, camera, avatar, lighting, animation |
| 14 | [React Three Fiber](https://github.com/pmndrs/react-three-fiber) | P0 | React renderer for Three.js; manage avatar/room/UI/scene state declaratively |
| 15 | [three-vrm](https://github.com/pixiv/three-vrm) | P0 | VRM avatar runtime; use for initial animation experiments and format reference |
| 16 | [TalkingHead](https://github.com/met4citizen/TalkingHead) | P0 | JavaScript 3D talking-head lib with audio-driven lip-sync; study expression timing and viseme integration |
| 17 | [threejs-talking-avatar](https://github.com/majidmanzarpour/threejs-talking-avatar) | Prototype | Browser talking-avatar using Three.js + WebGPU + facial motion; study for client-side expression integration |
| 18 | [Fang-Zhang/GaussianSplats3D-ThreeJS](https://github.com/Fang-Zhang/GaussianSplats3D-ThreeJS) | Research | Gaussian Splatting within Three.js; useful for understanding integration patterns |

---

## 3. Voice Cloning, Speech Recognition & TTS
**Priority: P0 — conversational experience quality**

### 3a. Speech Recognition (ASR)

| # | Repository | Priority | Notes |
|---|---|---|---|
| 19 | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) | P0 | Lightweight Whisper inference; CPU-capable, quantized; ideal for offline/mobile ASR |
| 20 | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | P0 | CTranslate2-based Whisper; **4× faster** than openai-whisper with lower memory; supports batched inference and streaming; preferred for server-side ASR |
| 21 | [IndicConformerASR](https://github.com/AI4Bharat/IndicConformerASR) | P0 | Indic-language ASR (22 languages); benchmark against Whisper for Hindi/Marathi/multilingual |
| 21b | [OpenWhispr](https://github.com/OpenWhispr/openwhispr) | Reference | **MIT** ✅ (~12.2k ⭐) — Electron desktop voice dictation/meeting app (`whisper.cpp` + `sherpa-onnx` + AEC + VAD); study for Tauri desktop mic/AEC/diarization patterns, not for server/mobile core |

### 3b. Text-to-Speech (TTS) & Voice Cloning

| # | Repository / Model | Priority | License | Notes |
|---|---|---|---|---|
| 22 | [F5-TTS](https://github.com/SWivid/F5-TTS) | P0 | MIT (code) / ⚠️ **CC-BY-NC-4.0 (weights)** | Zero-shot voice cloning via flow-matching; **official weights are non-commercial only** — use `IndicF5` weights for commercial Indic |
| 23 | [IndicF5](https://github.com/AI4Bharat/IndicF5) | P0 | **MIT (code + weights)** ✅ | F5-TTS finetuned on 1,417 hrs (11 core Indic languages); commercial-safe primary candidate for Indian voice cloning |
| 24 | [CosyVoice](https://github.com/FunAudioLLM/CosyVoice) | P1 | Apache 2.0 | Alibaba's multilingual TTS with voice cloning; CosyVoice2 and CosyVoice3 available; check Indic support |
| 25 | [OpenVoice](https://github.com/myshell-ai/OpenVoice) | P1 | MIT | Instant voice cloning; tone-color transfer; MyShell AI; supports cross-lingual transfer |
| 26 | [Chatterbox](https://github.com/resemble-ai/chatterbox) | P1 | MIT | Resemble AI open-source TTS; zero-shot cloning; expressive speech; compare with F5-TTS |
| 27 | [VoxCPM](https://github.com/OpenBMB/VoxCPM) | Research | Verify | Reference-conditioned voice generation; benchmark latency, similarity, memory requirements |
| 28 | [IndicF5 (HF)](https://huggingface.co/ai4bharat/IndicF5) | P0 | — | Model weights for IndicF5; 22 Indic languages |
| 29 | [indic-parler-tts](https://huggingface.co/ai4bharat/indic-parler-tts) | P1 | — | AI4Bharat's Parler-TTS based model for Indic languages; alternative to IndicF5 |
| 30 | [M5-TTS](https://github.com/ASLP-lab/M5-TTS) | Research | Verify | Massively multilingual TTS; study for coverage of Indic languages |
| 31 | [GLM-4-Voice](https://github.com/zai-org/GLM-4-Voice) | Research | Verify | End-to-end voice conversation LLM; study for real-time voice interaction architecture |
| 32 | [MuseTalk](https://github.com/TMElyralab/MuseTalk) | Research | — | Audio-driven talking-face generation; benchmark lip-sync quality; don't use video as substitute for 3D avatar |

---

## 4. Memory, Agents & Orchestration
**Priority: P0 — intelligence and long-term memory**

| # | Repository | Priority | Notes |
|---|---|---|---|
| 33 | [pgvector](https://github.com/pgvector/pgvector) | P0 | Vector similarity search in PostgreSQL; store/retrieve memory embeddings with semantic search |
| 34 | [LangGraph](https://github.com/langchain-ai/langgraph) | Optional | Stateful agent orchestration, durable workflows, tool execution; consider once agent logic exceeds custom runtime |
| 35 | [Temporal Python SDK](https://github.com/temporalio/sdk-python) | Later | Durable execution, retries, long-running workflows; integrate once media ingestion/avatar gen becomes complex |
| 36 | [Generative Agents](https://github.com/joonspk-research/generative_agents) | Research | Research reference for memory, reflection, planning in simulated environments; relevant for future autonomous behavior |

---

## 5. Additional Research References

| Repository | Category | Notes |
|---|---|---|
| [WestonGFX/waifu-rt3d](https://github.com/WestonGFX/waifu-rt3d) | Architecture reference | FastAPI + Three.js companion-oriented project; useful as architecture reference |
| [awesome_talking_head](https://github.com/congvmit/awesome_talking_head) | Survey | Talking-head research collection |
| [Avatar engines catalog](https://github.com/nirholas/three.ws/blob/main/docs/avatar-engines.md) | Reference | Catalog of avatar engines and licensing |
| [tts-bench](https://github.com/5uck1ess/tts-bench) | Evaluation | TTS benchmark results; useful for comparing voice models |
| [IntelLabs/LiveAvatar](https://github.com/IntelLabs/LiveAvatar) | Research | Intel's live avatar research; study reconstruction approach |
| [airi-v3d-game](https://github.com/0xSelenicDove/airi-v3d-game) | Reference | 3D AI avatar game prototype |

---

## 6. Prioritized Implementation Order

### Start Here (Week 1)
1. **gsplat-talkinghead** — Gaussian avatar + Three.js + audio + expression pipeline
2. **Three.js** — Build the actual room and scene runtime
3. **TalkingHead** — Study audio timing, visemes and avatar expressions
4. **faster-whisper** — Server-side ASR with batch/streaming support
5. **F5-TTS + IndicF5** — Voice synthesis and Indic voice cloning

### Then (Weeks 2-5)
6. **OpenVoice / Chatterbox** — Benchmark against IndicF5 for voice quality
7. **CosyVoice** — Evaluate multilingual capability and streaming latency
8. **LivePortrait** — 2D portrait animation fallback if 3D reconstruction is too slow
9. **Generative Agents** — Study memory/reflection patterns for future autonomy

---

## 7. Updated Full Shortlist

| # | Repository | Category | Priority |
|---|---|---|---|
| 1 | LAM | Avatar reconstruction | P0 |
| 2 | gsplat-talkinghead | 3D talking head | P0 |
| 3 | DECA | Facial reconstruction | Research |
| 4 | Stable Fast 3D | Image-to-3D | Research |
| 5 | Spark | Gaussian rendering | P0 |
| 6 | gaussian-splatting (INRIA) | 3DGS reference | Research |
| 7 | GaussianAvatar | Avatar animation | Research |
| 8 | LivePortrait | Portrait animation | P1 |
| 9 | EchoMimic | Audio portrait | Research |
| 10 | mobile-gs | Mobile 3DGS | Research |
| 11 | realtime-avatar | Browser Gaussian avatar | P1 |
| 12 | Three.js | Scene engine | P0 |
| 13 | React Three Fiber | React 3D | P0 |
| 14 | three-vrm | Avatar runtime | P0 |
| 15 | TalkingHead | Lip-sync | P0 |
| 16 | threejs-talking-avatar | Browser avatar prototype | Prototype |
| 17 | whisper.cpp | ASR (edge/mobile) | P0 |
| 18 | faster-whisper | ASR (server, fast) | P0 |
| 19 | IndicConformerASR | Indic ASR | P0 |
| 20 | F5-TTS | TTS foundation | P0 |
| 21 | IndicF5 | Indic TTS + cloning | P0 |
| 22 | CosyVoice | Multilingual TTS | P1 |
| 23 | OpenVoice | Voice cloning | P1 |
| 24 | Chatterbox | Expressive TTS | P1 |
| 25 | VoxCPM | Voice gen research | Research |
| 26 | indic-parler-tts | Indic TTS alt | P1 |
| 27 | M5-TTS | Multilingual TTS | Research |
| 28 | GLM-4-Voice | Voice LLM | Research |
| 29 | MuseTalk | Lip-sync research | Research |
| 30 | pgvector | Memory search | P0 |
| 31 | LangGraph | Agent orchestration | Optional |
| 32 | Temporal Python SDK | Durable workflow | Later |
| 33 | Generative Agents | Simulation research | Research |

---

> **License reminder:** A permissive code license does not automatically grant commercial rights to bundled model weights, pretrained checkpoints, sample avatars, or third-party training datasets. Verify each separately before integrating into a commercial product.
