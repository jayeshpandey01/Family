# Desktop Local Audio, VAD & Acoustic Echo Cancellation (AEC) Architecture

**Reference Pattern:** [`OpenWhispr/openwhispr`](https://github.com/OpenWhispr/openwhispr) (`MIT`)  
**Target Runtime:** Tauri v2 (`frontend/src-tauri/`) + WebSocket Streaming (`frontend/src/lib/ws.ts`)

---

## 1. Why Acoustic Echo Cancellation (AEC) Is Critical

When the Personal AI World 3D avatar speaks (`IndicF5` or `Chatterbox` TTS) over desktop or mobile speakers, the user's microphone picks up the avatar's playback audio. Without AEC + Voice Activity Detection (VAD):
- The ASR pipeline transcribes the avatar's own voice.
- Turn-taking breaks because the agent treats its own playback as a user interruption.

## 2. OpenWhispr-Inspired Local Pipeline Mapping

| OpenWhispr Component | Role | Personal AI World Tauri v2 Mapping |
|---|---|---|
| `meeting-aec-helper` | Native audio capture + loopback AEC | Tauri v2 native audio command bridge (or WebRTC `echoCancellation: true` baseline in `AudioCaptureController`) |
| `whisper-vad-model` | Speech/silence segmentation | Client-side VAD gate before streaming PCM frames over `ConversationSocket` (`/v1/conversations/{id}/stream`) |
| `whisper.cpp` | Offline local STT (Metal / CUDA / CPU) | Optional desktop low-latency draft transcripts (`transcript.partial`) |
| `sherpa-onnx` | Fast local ASR / speaker embedding | Optional local speaker verification |

## 3. Hardware & Platform Caveats

- **macOS Intel (`x86_64`) `onnxruntime` Caveat:** `onnxruntime` dropped prebuilt macOS `x86_64` binaries starting in `v1.24+`. On Intel Macs, local `sherpa-onnx` speaker fingerprinting **must degrade gracefully** to server-side ASR/diarization (`faster-whisper` + `DiarizerProtocol` in `backend/worker/worker/asr/`).
- **Apple Silicon (`arm64`) & Web Baseline:** `AudioCaptureController` (`frontend/src/lib/audioCapture.ts`) enables browser/WebView `echoCancellation: true`, `noiseSuppression: true`, `autoGainControl: true`, and `sampleRate: 16000` by default, with an optional Tauri native bridge hook for push-to-talk and native loopback AEC.
