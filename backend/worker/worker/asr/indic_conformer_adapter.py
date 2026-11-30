import asyncio
import time
import wave
from pathlib import Path

from worker.core.logging import get_logger
from worker.jobs.media import TranscriptSegmentInput

logger = get_logger(__name__)


def _audio_duration_ms(audio_path: Path) -> int:
    try:
        with wave.open(str(audio_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or 16000
            return max(int((frames / rate) * 1000), 100)
    except Exception:
        return 1000


class IndicConformerTranscriber:
    """AI4Bharat/IndicConformerASR (MIT) adapter for Hindi/Marathi ASR."""

    def __init__(
        self,
        model_id: str = "ai4bharat/indic-conformer-600m-multilingual",
        language: str = "hi",
        sherpa_model_dir: str | None = None,
    ) -> None:
        self._model_id = model_id
        self._language = language
        self._sherpa_model_dir = sherpa_model_dir
        self._hf_model = None
        self._sherpa_recognizer = None

    def _run_inference_sync(self, audio_path: Path) -> str:
        # 1. Try sherpa-onnx if local ONNX model directory is provided
        if self._sherpa_model_dir:
            try:
                import numpy as np  # type: ignore[import-not-found]
                import sherpa_onnx  # type: ignore[import-not-found]

                if self._sherpa_recognizer is None:
                    self._sherpa_recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
                        encoder=str(Path(self._sherpa_model_dir) / "encoder.onnx"),
                        decoder=str(Path(self._sherpa_model_dir) / "decoder.onnx"),
                        joiner=str(Path(self._sherpa_model_dir) / "joiner.onnx"),
                        tokens=str(Path(self._sherpa_model_dir) / "tokens.txt"),
                    )
                with wave.open(str(audio_path), "rb") as wf:
                    pcm = wf.readframes(wf.getnframes())
                    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
                    rate = wf.getframerate()
                stream = self._sherpa_recognizer.create_stream()
                stream.accept_waveform(rate, samples)
                self._sherpa_recognizer.decode_stream(stream)
                return str(stream.result.text).strip()
            except ImportError:
                pass

        # 2. Try HuggingFace transformers + torchaudio (ai4bharat/indic-conformer-600m-multilingual)
        try:
            import torch  # type: ignore[import-not-found]
            import torchaudio  # type: ignore[import-not-found]
            from transformers import AutoModel  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                f"IndicConformerASR ({self._model_id}) requires torch/torchaudio/transformers "
                "or sherpa-onnx; configure ASR_BACKEND=faster_whisper or stub for CPU hosts"
            ) from exc

        if self._hf_model is None:
            self._hf_model = AutoModel.from_pretrained(self._model_id, trust_remote_code=True)
            if torch.cuda.is_available():
                self._hf_model = self._hf_model.cuda()

        wav, sr = torchaudio.load(str(audio_path))
        if wav.shape[0] > 1:
            wav = torch.mean(wav, dim=0, keepdim=True)
        if sr != 16000:
            wav = torchaudio.functional.resample(wav, orig_freq=sr, new_freq=16000)
        if torch.cuda.is_available():
            wav = wav.cuda()

        with torch.inference_mode():
            transcript = self._hf_model(wav, self._language, "ctc")
        return str(transcript).strip()

    async def transcribe(self, audio_path: Path) -> list[TranscriptSegmentInput]:
        t0 = time.perf_counter()
        logger.info(
            "indic_conformer_transcribe",
            model_id=self._model_id,
            language=self._language,
            audio_path=str(audio_path),
        )
        text = await asyncio.to_thread(self._run_inference_sync, audio_path)
        if not text:
            return []

        total_ms = _audio_duration_ms(audio_path)
        words = text.split()
        step_ms = max(total_ms // max(len(words), 1), 1)
        word_items = [
            {
                "word": w,
                "start_ms": i * step_ms,
                "end_ms": min((i + 1) * step_ms, total_ms),
                "confidence": 0.92,
            }
            for i, w in enumerate(words)
        ]
        logger.info(
            "indic_conformer_complete",
            language=self._language,
            elapsed_ms=round((time.perf_counter() - t0) * 1000, 2),
        )
        return [
            TranscriptSegmentInput(
                start_ms=0,
                end_ms=total_ms,
                speaker_label="SPEAKER_00",
                language=self._language,
                text=text,
                confidence=0.92,
                words=word_items,
            )
        ]
