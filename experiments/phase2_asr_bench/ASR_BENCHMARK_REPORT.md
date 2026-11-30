# Phase 2 ASR Benchmark Report (Hindi, Marathi & Hinglish)

- **Mode:** `smoke_harness`
- **System RAM:** `16.0 GB`

| Adapter | Language | WER | CER | RTF | RSS (GB) | Peak VRAM (MB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| faster-whisper (large-v3-turbo) | `hi` | 0.0 | 0.0 | 0.0001 | 0.026 | N/A |
| faster-whisper (large-v3-turbo) | `mr` | 0.2 | 0.0392 | 0.0 | 0.026 | N/A |
| faster-whisper (large-v3-turbo) | `hi-en` | 0.0 | 0.0 | 0.0 | 0.026 | N/A |
| AI4Bharat/IndicConformerASR (MIT) | `hi` | 0.0 | 0.0 | 0.0 | 0.026 | N/A |
| AI4Bharat/IndicConformerASR (MIT) | `mr` | 0.0 | 0.0 | 0.0 | 0.026 | N/A |
| AI4Bharat/IndicConformerASR (MIT) | `hi-en` | 0.25 | 0.3091 | 0.0 | 0.026 | N/A |

**Routing Recommendation:** Use `IndicConformerASR` (`MIT`) for pure `hi`/`mr` and `faster-whisper` (`MIT`, CTranslate2) for `hi-en` (Hinglish) code-switching.
