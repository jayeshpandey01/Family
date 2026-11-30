# Personal AI World — Technology Research

**Scope:** Primary-source technical research on the technologies referenced in the Personal AI World project, including the "Design Personal AI World" ChatGPT conversation (2026-11-27).  
**Related:** For the step-by-step **Image/Video → 3D Avatar → Lip-Sync & Animation** pipeline breakdown, see [avatar_3d_lipsync_pipeline.md](./avatar_3d_lipsync_pipeline.md).  
**Method:** Claims verified against official repositories, documentation, and primary literature.

---

## Executive Summary

The key new technologies from the follow-up research session that should be incorporated into the Personal AI World stack:

1. **faster-whisper** — replace or supplement `openai-whisper` for server-side ASR (4× faster, batching, streaming); MIT ✅
2. **F5-TTS code** (MIT ✅) — but ⚠️ **F5-TTS weights are CC-BY-NC-4.0 (non-commercial only)** — do NOT use in production without retraining; use IndicF5 weights instead
3. **IndicF5** — MIT license including weights ✅; best-in-class for 11 Indian languages; primary Indic TTS choice
4. **OpenVoice** — MIT ✅ (~38k stars); useful for cross-lingual voice style transfer; **not suitable for native Hindi TTS**
5. **Chatterbox** — MIT ✅; best-in-class emotion/expressiveness for English; Hindi needs phoneme work
6. **CosyVoice** — Apache 2.0 ✅; instruction-conditioned style control; Indic support limited
7. **LivePortrait** — MIT ✅; fast 2D portrait animation; viable 2D fallback while 3D pipeline is built (Weeks 1–5)
8. ⚠️ **INRIA gaussian-splatting** — **custom non-commercial license — cannot use commercially**; use `gsplat` (Apache 2.0) for training, `mkkellogg/GaussianSplats3D` (MIT) for browser rendering
9. **WebGPU + Three.js native 3DGS** — Three.js WebGPURenderer now has native `.ply`/`.spz` loading; ~2ms frame time for 6M+ splats

> **Critical license blockers:** F5-TTS weights (CC-BY-NC-4.0) and graphdeco-inria/gaussian-splatting (non-commercial) cannot be used in a commercial product. Switch to IndicF5 weights and gsplat/GaussianSplats3D respectively.

---

## 1. Speech Recognition (ASR)

### 1.1 faster-whisper

- **Repository:** https://github.com/SYSTRAN/faster-whisper
- **License:** MIT
- **Backend:** CTranslate2 (C++ inference engine from SYSTRAN)
- **Paper:** Based on [OpenAI Whisper](https://arxiv.org/abs/2212.04356)

**Key capabilities:**
- **4× faster** than the original `openai-whisper` on the same hardware, with ~2× less memory usage
- **int8 quantization** support — further reduces memory and latency
- **Batched inference** — transcribe multiple audio segments simultaneously (critical for high-throughput server)
- **Word-level timestamps** — precise alignment for subtitle/lip-sync use cases
- **Streaming / chunked transcription** via VAD (voice activity detection) integration with `silero-vad`
- Supports all 99 Whisper languages including Hindi (`hi`)

**Comparison with whisper.cpp:**

| Feature | faster-whisper | whisper.cpp |
|---|---|---|
| Backend | Python/CTranslate2 | C++ / GGML |
| CPU inference | ✅ | ✅ Excellent |
| GPU (CUDA) | ✅ | Partial |
| Batch inference | ✅ | Limited |
| Streaming | ✅ with VAD | ✅ |
| Python API | Native | Via bindings |
| Best for | Server-side | Edge/mobile |

**Integration recommendation:** Use `faster-whisper` as the primary server-side ASR engine. Use `whisper.cpp` for mobile/offline use cases. Both should be benchmarked against `IndicConformerASR` on Hindi/Marathi WER before finalizing.

---

### 1.2 IndicConformerASR

- **Repository:** https://github.com/AI4Bharat/IndicConformerASR
- **License:** MIT (code); MIT for model weights (AI4Bharat)
- **Languages:** 22 Indian languages
- **Architecture:** Conformer-based ASR (Transformer + Convolution)

**Key capabilities:**
- Native Indic ASR, purpose-trained on Indian-language speech
- Supports code-switching (Hindi-English mixing) in some variants
- Available via `sherpa-onnx` for edge deployment
- HuggingFace collections: [ai4bharat/indicconformer](https://huggingface.co/collections/ai4bharat/indicconformer)

**Benchmark decision point:** Compare `IndicConformerASR` vs `faster-whisper` on a Hindi/Marathi test set before choosing. If WER on target languages is similar, `faster-whisper`'s batching/streaming advantages may make it preferable as a single unified ASR engine.

---

### 1.3 OpenWhispr (Desktop Voice Dictation & Local Audio Reference)

- **Repository:** https://github.com/OpenWhispr/openwhispr (v1.12.2, ~12.2k stars, active)
- **License:** MIT ✅
- **Stack:** Electron + Vite + native OS helpers (macOS, Windows, Linux)

**What it actually is:**
An end-user, privacy-first **desktop voice-to-text dictation, meeting transcription, and voice-hotkey AI assistant** app (open-source alternative to WisprFlow / Granola). Under the hood (`package.json`), it orchestrates:
- `whisper.cpp` (local Whisper ASR) & `sherpa-onnx` (NVIDIA Parakeet + local speaker diarization/voice fingerprinting)
- `whisper-vad-model` (VAD) & `meeting-aec-helper` (acoustic echo cancellation)
- `llama-server` (local LLM) & `qdrant` (local semantic notes search)
- Cloud/BYOK support (OpenAI, Anthropic, Gemini, Groq, OpenRouter)

**Fit for Personal AI World:**
- **Not a drop-in backend or 3D runtime:** It is an Electron desktop dictation app, not an embeddable FastAPI ASR service, Capacitor mobile module, TTS/voice-cloning engine, or 3D avatar renderer.
- **Where to leverage it:** Use its local audio pipeline (`whisper.cpp` + `sherpa-onnx` + `whisper-vad-model` + `meeting-aec-helper` for echo cancellation during live avatar speech) as an **architecture reference** if you add offline/on-device voice input to Personal AI World's **Tauri** desktop app. Note also its macOS Intel caveat: ONNX Runtime dropped macOS `x86_64` binaries in v1.24+, disabling live speaker fingerprinting on Intel Macs.

---

## 2. Text-to-Speech (TTS) & Voice Cloning

### 2.1 F5-TTS

- **Repository:** https://github.com/SWivid/F5-TTS
- **Paper:** [arXiv:2407.11174](https://arxiv.org/abs/2407.11174) — "F5-TTS: A Fairytaler that Fakes Fluent and Faithful Speech with Flow Matching"
- **Code License:** MIT ✅
- ⚠️ **Weight License: CC-BY-NC-4.0 (non-commercial only)** — cannot use official weights in a commercial product
- **Architecture:** Flow-matching (rectified flows) over a Diffusion Transformer (DiT) backbone

**Key capabilities:**
- **Zero-shot voice cloning:** given a 3–10 second reference audio clip, clone the voice without fine-tuning
- **Flow-matching:** faster inference than diffusion-based models (fewer sampling steps)
- **Streaming output:** supports chunked audio generation for real-time playback
- **High naturalness:** competitive with state-of-the-art on VCTK/LibriTTS benchmarks
- Operates on mel spectrograms → vocoder (BigVGAN-based) pipeline

**Relationship to IndicF5:** IndicF5 is a fine-tune of F5-TTS on 22 Indian languages using AI4Bharat's Rasa dataset.

**Integration:** F5-TTS should be the base model for voice generation. Use IndicF5 weights for Indic language outputs, and vanilla F5-TTS for English.

> ⚠️ **Commercial license warning:** The official F5-TTS weights are **CC-BY-NC-4.0 (non-commercial)**. For production, use **IndicF5** (MIT weights) for Indic languages. For English commercial use, benchmark Chatterbox (MIT) or fine-tune F5-TTS on permissively-licensed data.

---

### 2.2 IndicF5

- **Repository:** https://github.com/AI4Bharat/IndicF5
- **HuggingFace:** https://huggingface.co/ai4bharat/IndicF5
- **License:** MIT (code AND model weights) ✅ — commercial use permitted
- **Languages:** 11 Indian languages natively: Hindi, Bengali, Gujarati, Tamil, Telugu, Kannada, Malayalam, Marathi, Odia, Punjabi, Assamese (successor Indic-Speak expands to 22)
- **Training data:** 1,417 hours curated Indic speech from [Rasa TTS Dataset](https://huggingface.co/datasets/ai4bharat/rasa-tts-dataset)

**Key capabilities:**
- Fine-tuned F5-TTS on Rasa TTS Dataset — large-scale Indic speech corpus
- Zero-shot voice cloning with Indian reference voices; correctly handles schwa deletion and Devanagari conjunct clusters (no Americanized accent)
- Cross-lingual cloning (Hindi → Tamil with same voice timbre)
- RTF < 1.0 on modern GPU
- Currently maintained and actively developed (PRs/issues active as of 2026)

**Current limitations (from GitHub issues):**
- Streaming not yet fully supported in all inference modes (check PR #30)
- Some phoneme coverage gaps in less-resourced languages

**Integration:** Primary TTS for Indian-language output. Run as a cloud GPU worker. Stream audio chunks back to client via WebSocket.

---

### 2.3 OpenVoice

- **Repository:** https://github.com/myshell-ai/OpenVoice
- **Paper:** [arXiv:2312.01479](https://arxiv.org/abs/2312.01479) — "OpenVoice: Versatile Instant Voice Cloning"
- **License:** MIT
- **Organization:** MyShell AI

**Architecture — Tone Color Converter:**
OpenVoice uses a two-stage approach:
1. A base TTS speaker generates speech with the target content and language
2. A "Tone Color Converter" model extracts voice timbre from a reference clip and applies it to the generated speech

**Key capabilities:**
- **Instant cloning:** no fine-tuning; extract and transfer in one forward pass
- **Cross-lingual:** the base TTS can be in any language; timbre transfer works across languages
- **OpenVoice V2** (2024) improves stability and voice similarity
- MIT license covers code AND model weights

**Limitation:**
- Quality depends on the base TTS model chosen.
- **No native Devanagari / Hindi TTS:** officially supports EN, ES, FR, ZH, JA, KO (only an "Indian English accent" style profile). Not suitable for native Hindi TTS — use `IndicF5` instead.
- Two-stage pipeline adds latency overhead and makes real-time streaming harder.

**Integration:** Useful when a user wants to quickly clone a voice without latency-intensive generation. Potential for a "quick preview" cloning mode vs. IndicF5's higher-fidelity output.

---

### 2.4 Chatterbox (Resemble AI)

- **Repository:** https://github.com/resemble-ai/chatterbox
- **HuggingFace:** https://huggingface.co/ResembleAI/chatterbox
- **License:** MIT (code + model weights) ✅
- **Status:** Archived by Resemble AI; weights remain publicly available on HuggingFace
- **Organization:** Resemble AI

**Variants & Key capabilities:**
- **Chatterbox Original (~500M):** High-fidelity expressive TTS with paralinguistic tags (`[laugh]`, `[cough]`, `[sigh]`) and emotion exaggeration slider
- **Chatterbox Turbo (~350M):** 1-step diffusion variant optimized for low-latency conversational voice agents
- **Chatterbox Multilingual V3 (~500M):** 23+ languages including Hindi (though native Hindi phonology is inferior to `IndicF5` without LoRA fine-tuning)
- **Zero-shot voice cloning:** ~10s reference audio clip
- **Built-in PerTh watermarking** for synthetic speech provenance

**Limitation:** English-primary. Indic language support is unverified — benchmark before assuming multilingual capability.

**Integration:** Benchmark against F5-TTS for English-language output. If naturalness/expressiveness is better, use Chatterbox for English + IndicF5 for Indic languages in the same voice engine interface.

---

### 2.5 CosyVoice (Alibaba / FunAudioLLM)

- **Repository:** https://github.com/FunAudioLLM/CosyVoice
- **HuggingFace:** https://huggingface.co/FunAudioLLM/CosyVoice2-0
- **License:** Apache 2.0
- **Versions:** CosyVoice → CosyVoice2 (2024) → CosyVoice3 (2025, `Fun-CosyVoice3-0` on HuggingFace)

**Key capabilities:**
- **Instruction-based style control:** "speak faster", "sound excited", "use a formal tone" — via natural language instruction
- **Zero-shot cloning** via reference audio
- **Streaming inference** (CosyVoice2+)
- **Multilingual:** Chinese, English, Japanese, Korean, Cantonese primary; some Hindi support in newer versions
- Fine-tuning framework available

**Indic language status:** CosyVoice3 adds more languages but Indic support is limited. Benchmark before depending on it for Hindi/Marathi.

**Integration:** Worth evaluating for the instruction-based style control feature (not available in F5-TTS or IndicF5). If CosyVoice3 Indic quality is acceptable, its style-control feature could add natural conversational expressiveness.

---

### 2.6 indic-parler-tts (AI4Bharat)

- **HuggingFace:** https://huggingface.co/ai4bharat/indic-parler-tts
- **License:** Apache 2.0 (Parler-TTS base); verify weights

**Key capabilities:**
- Based on [Parler-TTS](https://github.com/huggingface/parler-tts) — instruction-conditioned TTS
- Supports natural language description of speaking style: "a woman with a clear voice speaking slowly"
- Covers major Indic languages

**Integration:** Alternative to IndicF5 when instruction-based style control for Indic languages is needed. Benchmark voice quality against IndicF5.

---

### 2.7 Comparison Matrix — TTS Options

| Model | Indic Quality | English Quality | Style Control | Streaming | License | Recommendation |
|---|---|---|---|---|---|---|
| IndicF5 | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ❌ | Partial | MIT | **Primary Indic TTS** |
| F5-TTS | ⭐⭐ (base) | ⭐⭐⭐⭐ | ❌ | ✅ | MIT | **English base / Indic via fine-tune** |
| OpenVoice V2 | ⭐⭐⭐ (transfer) | ⭐⭐⭐ | ❌ | ❌ | MIT | Quick cloning prototype |
| Chatterbox | ❓ | ⭐⭐⭐⭐⭐ | ⭐⭐⭐ | ✅ | MIT | **English expressiveness benchmark** |
| CosyVoice3 | ⭐⭐ | ⭐⭐⭐⭐ | ⭐⭐⭐⭐ | ✅ | Apache 2.0 | Style control evaluation |
| indic-parler-tts | ⭐⭐⭐⭐ | ⭐⭐⭐ | ⭐⭐⭐ | ❓ | Apache 2.0 | Indic style-control alternative |
| VoxCPM | ⭐⭐ | ⭐⭐⭐ | ❓ | ❓ | Verify | Research reference |
| MuseTalk | — | — | — | — | — | Lip-sync research only |

---

## 3. Avatar & Rendering

### 3.1 Gaussian Splatting (INRIA)

- **Repository:** https://github.com/graphdeco-inria/gaussian-splatting
- **Paper:** "3D Gaussian Splatting for Real-Time Novel View Synthesis" (Kerbl et al., SIGGRAPH 2023, [arXiv:2308.04079](https://arxiv.org/abs/2308.04079))
- **License:** Gaussian-Splatting License (non-commercial for the original repo); verify before commercial use

**Algorithm overview:**
1. Input: set of calibrated photos (via COLMAP SfM)
2. Initialize 3D Gaussians at sparse point cloud positions
3. Optimize Gaussian parameters (position, covariance/scale/rotation, opacity, spherical harmonics color) via differentiable rasterization
4. Render: project Gaussians to 2D, alpha-composite in depth order

**Key properties:**
- **Real-time rendering:** 30+ FPS at 1080p on modern GPU for static scenes
- **High photorealism:** captures specular reflections, fine details, soft shadows
- **No mesh:** purely volumetric representation — complex to animate/rig

**Browser rendering options:**
- [Spark](https://github.com/sparkjsdev/spark) — Three.js-compatible splat renderer
- [GaussianSplats3D](https://github.com/mkkellogg/GaussianSplats3D) — Three.js-based splat viewer
- [antimatter15/splat](https://github.com/antimatter15/splat) — WebGL splat renderer

**Use in this project:**
- **Room/environment:** reconstruct the agent's "room" from photos using 3DGS → render as a photorealistic background
- **Avatar:** Gaussian-based head avatars (via LAM) for the agent face; separate from scene splat
- **Not recommended:** using 3DGS alone for a fully animatable body avatar (limited deformation support)

**License note:** The INRIA original repo uses a custom non-commercial license. Many derivative implementations use MIT/Apache. Verify which library you use for commercial deployment.

---

### 3.2 mobile-gs (Mobile Gaussian Splatting)

- **Repository:** https://github.com/xiaobiaodu/mobile-gs
- **Paper:** CVPR 2025 — "Mobile-GS: Real-Time Gaussian Splatting on Mobile Devices"

**Key innovations:**
- Hardware-aware LOD (Level of Detail) selection per device capability
- Compressed splat representation for mobile bandwidth/memory
- Achieves real-time (30+ FPS) on midrange mobile GPU

**Integration:** Study compression and LOD strategies for the mobile client. The Personal AI World targets 30 FPS on midrange mobile — mobile-gs provides the roadmap for how to achieve this with Gaussian assets.

---

### 3.3 LivePortrait

- **Repository:** https://github.com/KwaiVGI/LivePortrait
- **Paper:** [arXiv:2407.03168](https://arxiv.org/abs/2407.03168)
- **License:** MIT
- **Organization:** Kuaishou Technology

**Key capabilities:**
- Animate a portrait image using driving video or expression/pose coefficients
- Separate appearance (identity photo) from motion (driving signals)
- Very fast inference — suitable for real-time animation with pre-computed driving signals
- Supports retargeting (driving one face with another face's motion)

**Use in this project:**
- **2D prototype fallback:** while full 3D reconstruction pipeline is under development, LivePortrait provides a quick path to a "talking portrait" experience
- **Expression transfer:** can drive avatar expressions from live webcam input
- **Not a 3D avatar:** output is 2D video frames, not a 3D renderable scene

**Integration timeline:** Use in Weeks 1–4 for rapid prototyping and stakeholder demos, while the 3D pipeline (gsplat-talkinghead/LAM) is being built.

---

### 3.4 EchoMimic

- **Repository:** https://github.com/BadToBest/EchoMimic
- **Paper:** [arXiv:2407.08136](https://arxiv.org/abs/2407.08136)

**Key capabilities:**
- Audio-driven portrait video generation
- Separates reference appearance from audio-driven motion
- Produces temporally coherent talking-head video

**vs. MuseTalk:** Compare generation quality, latency, and frame rate before choosing between these for 2D talking-head references.

**Integration:** Research reference only; not a replacement for 3D avatar.

---

## 4. Browser Rendering Architecture for Gaussian Avatars

### Challenge
Gaussian Splatting (3DGS) avatars are volumetric, not mesh-based. Standard Three.js skeletal animation does not apply. Animating a Gaussian avatar requires:

1. **Expression-conditional Gaussian generation:** model learns to generate different Gaussian configurations for different expressions (like LAM)
2. **Blendshape Gaussians:** define a set of basis Gaussian configurations, linearly blend them for real-time expression control
3. **Dynamic 3DGS:** predict Gaussian offsets from expression/pose codes per frame

### Recommended architecture for browser

```
Audio → faster-whisper → Text
     → TTS (IndicF5) → Audio chunks → Lip-sync signals (visemes)

Viseme sequence → Expression codes → Gaussian blendshape weights
                                    → WebGL splat renderer (Spark)
                                    → Composited over splat scene background
```

### Performance targets
- **Desktop:** 60 FPS, 1080p
- **Midrange mobile:** 30 FPS, 720p
- **Low-end fallback:** 2D LivePortrait at 15 FPS

### WebGPU considerations
WebGPU (Chrome 113+) enables compute shaders that significantly improve Gaussian sorting and rendering performance. Plan for a WebGL baseline with optional WebGPU enhancement path. `React Three Fiber` supports WebGPU via `@react-three/fiber` experimental renderer.

---

## 5. Open Implementation References

### Integrated stacks to study

| Repository | What it demonstrates |
|---|---|
| [gsplat-talkinghead](https://github.com/NavodPeiris/gsplat-talkinghead) | LAM + Three.js + audio-to-expression pipeline |
| [realtime-avatar](https://github.com/ath92/realtime-avatar) | WebGL2 Gaussian head + blendshape rig + audio adapters |
| [TalkingHead](https://github.com/met4citizen/TalkingHead) | JavaScript lip-sync, viseme timing, expression blending |
| [airi-v3d-game](https://github.com/0xSelenicDove/airi-v3d-game) | 3D AI avatar in a game environment |
| [whitphx/realtime-interactive-avatar-lam](https://github.com/whitphx/realtime-interactive-avatar-lam) | Real-time interactive LAM avatar in browser |

---

## 6. License Quick Reference

| Repository | Code License | Weights License | Commercial OK? |
|---|---|---|---|
| faster-whisper | MIT | N/A | ✅ |
| IndicConformerASR | MIT | MIT (AI4Bharat) | ✅ Verify |
| F5-TTS | MIT | **CC-BY-NC-4.0** | ⚠️ **No (weights)** |
| IndicF5 | MIT | **MIT** | ✅ Yes |
| OpenVoice V2 | MIT | MIT | ✅ |
| Chatterbox | MIT | Verify HuggingFace | ✅ Likely |
| CosyVoice | Apache 2.0 | Apache 2.0 | ✅ |
| indic-parler-tts | Apache 2.0 | Verify | ✅ Likely |
| LAM | Verify | Verify | ⚠️ Check carefully |
| **gaussian-splatting (INRIA)** | **Custom NC** | **Custom NC** | **🚫 Non-commercial only** |
| gsplat (alternative) | Apache 2.0 | N/A | ✅ Use instead of INRIA |
| GaussianSplats3D (mkkellogg) | MIT | N/A | ✅ Use for browser rendering |
| Spark | MIT | N/A | ✅ |
| LivePortrait | MIT | Verify | ✅ Likely |
| Three.js | MIT | N/A | ✅ |
| React Three Fiber | MIT | N/A | ✅ |
| TalkingHead | MIT | N/A | ✅ |
| pgvector | MIT | N/A | ✅ |
| LangGraph | MIT | N/A | ✅ |

> **Always verify model weights separately from code licenses.** Training data licenses may also restrict commercial use.

---

## 7. Architecture Decisions Informed by Research

### Decision 1: ASR Stack
- **Server-side:** `faster-whisper` (CTranslate2, batch+stream, int8) — MIT ✅
- **Mobile/offline:** `whisper.cpp` (CPU-first, no Python dependency) — MIT ✅
- **Indic-first deployment:** Benchmark `IndicConformerASR`; prefer if WER is ≥10% better than faster-whisper on Hindi/Marathi

### Decision 2: TTS/Voice Cloning Stack
- **Primary (Indic):** `IndicF5` — 11 Indian languages natively, zero-shot cloning, **MIT weights** ✅
- ⚠️ **F5-TTS official weights = CC-BY-NC-4.0 (non-commercial)** — do NOT use in production without retraining
- **Primary (English):** Benchmark `Chatterbox` (MIT ✅) for expressiveness; `Chatterbox Turbo` for low-latency voice agents
- **Style control:** Evaluate `indic-parler-tts` (Apache 2.0) for Indic instruction-conditioned output; `CosyVoice3` for multilingual style control
- **Cross-lingual style transfer:** `OpenVoice` (MIT) — ⚠️ NOT native Hindi TTS; only Indian English accent; use for voice timbre transfer only
- **Lip-sync Hindi:** custom Devanagari phoneme-to-viseme mapping needed in `TalkingHead`

### Decision 3: Avatar Stack
- **MVP talking-head:** `gsplat-talkinghead` (LAM + Three.js) — highest photorealism; FLAME-anchored 4D Gaussian blendshapes for expression control
- **MVP fallback / quick prototype:** `LivePortrait` (MIT) + `TalkingHead` (MIT) — shippable Weeks 4–5; 2D portrait animated with lip-sync
- **Room/background scene:** Train with `gsplat` (Apache 2.0 ✅) → `.ply` → browser via `mkkellogg/GaussianSplats3D` (MIT ✅) or `Spark` (MIT ✅)
- ⚠️ **graphdeco-inria/gaussian-splatting = non-commercial license** — use `gsplat` as commercial alternative
- **Body animation:** VRM rigged mesh via `three-vrm` — controllable gestures and body
- **WebGPU:** Three.js WebGPURenderer has native `.ply`/`.spz` loading; ~2ms frame time for 6M+ splats in Chrome 113+

### Decision 4: Prototype vs. Production Avatar
Build two tracks simultaneously:
1. **Track A (Weeks 1–5):** LivePortrait + TalkingHead — faster path to working demo
2. **Track B (Weeks 6–10):** gsplat-talkinghead/LAM + 4D Gaussian expression blendshapes — full 3D production path

### Decision 5: TalkingHead + Hindi Lip-Sync Gap
`TalkingHead` has **no Hindi phoneme module built-in**. Required work:
- Implement custom Devanagari phoneme-to-viseme mapping table
- Use IndicF5 word timestamps (or faster-whisper forced alignment via WhisperX) to drive viseme timing
- Test against ARKit BlendShape targets in the GLB avatar

---

*Sources: GitHub repositories cited inline, arXiv papers linked, HuggingFace model cards, official documentation, research subagent verification (2026-11-27).*
