import asyncio
import math
import threading
from pathlib import Path
from typing import Any

from worker.asr.alignment import (
    DiarizerProtocol,
    NoOpWordAligner,
    SpeakerTurn,
    WordAlignerProtocol,
    assign_speaker_label,
)
from worker.core.logging import get_logger
from worker.jobs.media import TranscriptSegmentInput

logger = get_logger(__name__)


class FasterWhisperTranscriber:
    """Production CTranslate2 faster-whisper adapter with Silero VAD & word timestamps."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        device: str = "auto",
        compute_type: str = "int8",
        vad_filter: bool = True,
        beam_size: int = 5,
        diarizer: DiarizerProtocol | None = None,
        aligner: WordAlignerProtocol | None = None,
        model_instance: Any | None = None,
    ) -> None:
        self._model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self._vad_filter = vad_filter
        self._beam_size = beam_size
        self._diarizer = diarizer
        self._aligner: WordAlignerProtocol = aligner or NoOpWordAligner()
        self._model: Any | None = model_instance
        self._lock = threading.Lock()

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                logger.info(
                    "loading_faster_whisper_model",
                    model_size=self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                )
                self._model = WhisperModel(
                    self._model_size,
                    device=self._device,
                    compute_type=self._compute_type,
                )
        return self._model

    def _transcribe_sync(self, audio_path: Path) -> tuple[list[Any], str]:
        model = self._get_model()
        segments_iter, info = model.transcribe(
            str(audio_path),
            beam_size=self._beam_size,
            vad_filter=self._vad_filter,
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=True,
        )
        detected_lang = str(getattr(info, "language", "en") or "en")
        return list(segments_iter), detected_lang

    async def transcribe(self, audio_path: Path) -> list[TranscriptSegmentInput]:
        raw_segments, detected_lang = await asyncio.to_thread(self._transcribe_sync, audio_path)

        turns: list[SpeakerTurn] = []
        if self._diarizer is not None:
            turns = await self._diarizer.diarize(audio_path)

        mapped: list[TranscriptSegmentInput] = []
        for seg in raw_segments:
            start_ms = max(0, int(float(seg.start) * 1000))
            end_ms = max(int(float(seg.end) * 1000), start_ms)
            avg_logprob = float(getattr(seg, "avg_logprob", -0.5))
            confidence = round(min(max(math.exp(avg_logprob), 0.0), 1.0), 4)
            words = [
                {
                    "word": str(w.word),
                    "start_ms": max(0, int(float(w.start) * 1000)),
                    "end_ms": max(int(float(w.end) * 1000), max(0, int(float(w.start) * 1000))),
                    "probability": round(float(getattr(w, "probability", 1.0)), 4),
                }
                for w in (getattr(seg, "words", None) or [])
            ]
            seg_lang = str(getattr(seg, "language", None) or detected_lang)
            speaker = assign_speaker_label(start_ms, end_ms, turns, default="speaker_0")

            mapped.append(
                TranscriptSegmentInput(
                    start_ms=start_ms,
                    end_ms=end_ms,
                    speaker_label=speaker,
                    language=seg_lang,
                    text=str(seg.text).strip(),
                    confidence=confidence,
                    words=words,
                )
            )

        return await self._aligner.align(audio_path, mapped, detected_lang)
