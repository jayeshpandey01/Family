from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

INDIC_LANGUAGES = frozenset(
    {"hi", "mr", "bn", "gu", "ta", "te", "kn", "ml", "or", "pa", "as"}
)


@dataclass(frozen=True)
class VoiceSynthesizeRequest:
    """Normalized TTS synthesis request passed to commercial-safe adapters."""

    text: str
    language: str
    reference_wav_path: Path
    reference_text: str
    style_prompt: str | None = None
    exaggeration: float = 0.5


@dataclass(frozen=True)
class VoiceSynthesizeResult:
    """Synthesized 24 kHz WAV output and latency telemetry."""

    audio_bytes_wav: bytes
    sample_rate_hz: int
    duration_ms: int
    rtf: float
    ttfa_ms: float
    provider: str


class TTSAdapterProtocol(Protocol):
    """Queue- and model-agnostic TTS synthesis interface."""

    provider_name: str

    async def synthesize(self, req: VoiceSynthesizeRequest) -> VoiceSynthesizeResult: ...
