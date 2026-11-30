from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True)
class SpeakerTurn:
    """Diarized speaker turn in milliseconds."""

    start_ms: int
    end_ms: int
    speaker_label: str


class DiarizerProtocol(Protocol):
    """Optional speaker diarization interface (e.g., pyannote or sherpa-onnx)."""

    async def diarize(self, audio_path: Path) -> list[SpeakerTurn]: ...


class WordAlignerProtocol(Protocol):
    """Optional forced-alignment interface (e.g., WhisperX) for tightening word boundaries."""

    async def align(
        self, audio_path: Path, segments: list[Any], language: str
    ) -> list[Any]: ...


class NoOpWordAligner:
    """Default no-op aligner when WhisperX forced alignment is disabled."""

    async def align(
        self, audio_path: Path, segments: list[Any], language: str
    ) -> list[Any]:
        return segments


def assign_speaker_label(
    start_ms: int,
    end_ms: int,
    turns: list[SpeakerTurn],
    default: str = "speaker_0",
) -> str:
    """Return the speaker_label with maximum temporal overlap for [start_ms, end_ms]."""
    if not turns:
        return default

    best_label = default
    best_overlap = 0
    for turn in turns:
        overlap = min(end_ms, turn.end_ms) - max(start_ms, turn.start_ms)
        if overlap > best_overlap:
            best_overlap = overlap
            best_label = turn.speaker_label
    return best_label
