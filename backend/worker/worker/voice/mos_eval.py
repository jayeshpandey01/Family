import io
import struct
import wave
from dataclasses import dataclass
from uuid import UUID

import asyncpg

from worker.core.logging import get_logger
from worker.voice.interfaces import INDIC_LANGUAGES

logger = get_logger(__name__)


@dataclass(frozen=True)
class MOSResult:
    """Commercial-safe MOS evaluation scores (IndicMOS CC-BY-4.0, UTMOSv2 MIT, DNSMOS MIT)."""

    mos_indic: float | None
    mos_utmos: float | None
    dnsmos_ovrl: float


def resample_pcm16_24k_to_16k(pcm_24k: bytes) -> bytes:
    """Linearly downsample 24 kHz mono PCM16 to 16 kHz mono PCM16 (ratio 3:2)."""
    num_in = len(pcm_24k) // 2
    if num_in < 3:
        return pcm_24k
    samples = struct.unpack(f"<{num_in}h", pcm_24k[: num_in * 2])
    num_out = (num_in * 2) // 3
    out: list[int] = []
    for i in range(num_out):
        pos = i * 1.5
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, num_in - 1)]
        out.append(round(s0 * (1.0 - frac) + s1 * frac))
    return struct.pack(f"<{len(out)}h", *out)


def extract_pcm_from_wav(wav_bytes: bytes) -> bytes:
    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        return wf.readframes(wf.getnframes())


class MOSEvaluator:
    """Evaluates synthesized speech with IndicMOS (CC-BY-4.0), UTMOSv2 (MIT), and DNSMOS (MIT)."""

    def __init__(self, enabled: bool = False) -> None:
        self._enabled = enabled
        self._indic_model = None
        self._utmos_model = None
        self._dnsmos_model = None

    def _score_indic_live(self, pcm_16k: bytes) -> float:
        try:
            import indicmos  # type: ignore[import-not-found]
            import numpy as np

            if self._indic_model is None:
                self._indic_model = indicmos.load_model()
            arr = np.frombuffer(pcm_16k, dtype=np.int16).astype(np.float32) / 32768.0
            return round(float(self._indic_model.predict(arr, sr=16000)), 4)
        except ImportError as exc:
            raise RuntimeError(
                "IndicMOS (CC-BY-4.0) package/weights not installed; "
                "set MOS_EVAL_ENABLED=false for CI stub scoring"
            ) from exc

    def _score_utmos_live(self, pcm_16k: bytes) -> float:
        try:
            import numpy as np
            import utmosv2  # type: ignore[import-not-found]

            if self._utmos_model is None:
                self._utmos_model = utmosv2.create_model(pretrained=True)
            arr = np.frombuffer(pcm_16k, dtype=np.int16).astype(np.float32) / 32768.0
            return round(float(self._utmos_model.predict(data=arr, sr=16000)), 4)
        except ImportError as exc:
            raise RuntimeError(
                "UTMOSv2 (MIT) package/weights not installed; "
                "set MOS_EVAL_ENABLED=false for CI stub scoring"
            ) from exc

    def _score_dnsmos_live(self, pcm_16k: bytes) -> float:
        try:
            import numpy as np
            from speechmos import dnsmos  # type: ignore[import-not-found]

            arr = np.frombuffer(pcm_16k, dtype=np.int16).astype(np.float32) / 32768.0
            res = dnsmos.run(arr, sr=16000)
            return round(float(res["ovrl_mos"]), 4)
        except ImportError as exc:
            raise RuntimeError(
                "DNSMOS P.835 (MIT, speechmos) not installed; "
                "set MOS_EVAL_ENABLED=false for CI stub scoring"
            ) from exc

    def evaluate(self, wav_24k_bytes: bytes, language: str) -> MOSResult:
        pcm_24k = extract_pcm_from_wav(wav_24k_bytes)
        pcm_16k = resample_pcm16_24k_to_16k(pcm_24k)
        lang = language.lower().strip()

        if not self._enabled:
            # Deterministic proxy ONLY when enabled=False in CI
            mos_indic = 4.15 if lang in INDIC_LANGUAGES else None
            mos_utmos = 4.25 if lang == "en" else None
            return MOSResult(mos_indic=mos_indic, mos_utmos=mos_utmos, dnsmos_ovrl=3.95)

        mos_indic = self._score_indic_live(pcm_16k) if lang in INDIC_LANGUAGES else None
        mos_utmos = self._score_utmos_live(pcm_16k) if lang == "en" else None
        dnsmos_ovrl = self._score_dnsmos_live(pcm_16k)
        return MOSResult(mos_indic=mos_indic, mos_utmos=mos_utmos, dnsmos_ovrl=dnsmos_ovrl)


async def persist_mos_scores(
    pool: asyncpg.Pool,
    workspace_id: UUID,
    turn_id: UUID,
    scores: MOSResult,
) -> None:
    """Persist commercial-safe MOS metrics under paw_app RLS."""
    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_workspace_id', $1, true)", str(workspace_id)
            )
            await conn.execute(
                """
                UPDATE voice_stream_metrics
                SET mos_indic = COALESCE($3, mos_indic),
                    mos_utmos = COALESCE($4, mos_utmos),
                    dnsmos_ovrl = COALESCE($5, dnsmos_ovrl)
                WHERE workspace_id = $1 AND turn_id = $2
                """,
                workspace_id,
                turn_id,
                scores.mos_indic,
                scores.mos_utmos,
                scores.dnsmos_ovrl,
            )
