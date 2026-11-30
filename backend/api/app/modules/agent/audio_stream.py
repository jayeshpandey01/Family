import asyncio
import io
import math
import re
import struct
import wave
from typing import Any
from uuid import UUID

import asyncpg
import httpx

from app.core.config import get_settings
from app.core.consent import _record_denied_audit, is_consent_currently_active
from app.core.db import TenantContext
from app.core.repository import ConsentRepository

PCM_SAMPLE_RATE = 24000
PCM_FRAME_SAMPLES = 480  # 20 ms at 24 kHz
PCM_FRAME_BYTES = PCM_FRAME_SAMPLES * 2  # 960 bytes
CODEC_PCM_24K = 0x01
CODEC_OPUS_24K = 0x02

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[।.?!])\s+")


class ClauseChunker:
    """Buffers text deltas and flushes speakable clauses on sentence/comma boundaries."""

    def __init__(self, min_clause_chars: int = 24) -> None:
        self._min_clause_chars = min_clause_chars
        self._buffer = ""

    def push(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buffer += delta
        flushed: list[str] = []
        parts = _SENTENCE_SPLIT_RE.split(self._buffer)
        if len(parts) > 1:
            for part in parts[:-1]:
                cleaned = part.strip()
                if cleaned:
                    flushed.append(cleaned)
            self._buffer = parts[-1]

        while "," in self._buffer and len(self._buffer) >= self._min_clause_chars:
            idx = self._buffer.find(",")
            head = self._buffer[: idx + 1].strip()
            rest = self._buffer[idx + 1 :].lstrip()
            if len(head) >= self._min_clause_chars:
                flushed.append(head)
                self._buffer = rest
            else:
                break
        return flushed

    def flush(self) -> list[str]:
        rem = self._buffer.strip()
        self._buffer = ""
        return [rem] if rem else []


def synthesize_clause_pcm16_sync(text: str, freq: float = 220.0) -> bytes:
    """Synthesize 24 kHz mono PCM16 audio for a text clause (deterministic baseline)."""
    duration_sec = min(max(len(text) * 0.045, 0.25), 6.0)
    num_samples = max(int(duration_sec * PCM_SAMPLE_RATE), PCM_FRAME_SAMPLES)
    frames = bytearray()
    for i in range(num_samples):
        t = i / PCM_SAMPLE_RATE
        env = math.sin(math.pi * min(1.0, i / max(num_samples - 1, 1)))
        sample = int(7500 * env * math.sin(2.0 * math.pi * freq * t))
        frames.extend(struct.pack("<h", sample))
    return bytes(frames)


def crossfade_pcm16(prev_tail: bytes, next_pcm: bytes, fade_samples: int = 288) -> bytes:
    """Overlap-add raised-cosine crossfade between adjacent clause PCM buffers."""
    if not prev_tail or not next_pcm:
        return next_pcm
    n = min(fade_samples, len(prev_tail) // 2, len(next_pcm) // 2)
    if n <= 0:
        return next_pcm
    tail_vals = struct.unpack(f"<{n}h", prev_tail[-n * 2 :])
    head_vals = struct.unpack(f"<{n}h", next_pcm[: n * 2])
    blended = bytearray()
    for i in range(n):
        alpha = 0.5 * (1.0 - math.cos(math.pi * (i + 1) / (n + 1)))
        val = max(-32768, min(32767, round((1.0 - alpha) * tail_vals[i] + alpha * head_vals[i])))
        blended.extend(struct.pack("<h", val))
    return bytes(blended) + next_pcm[n * 2 :]


def slice_pcm16_frames(pcm_bytes: bytes, frame_bytes: int = PCM_FRAME_BYTES) -> list[bytes]:
    """Slice 24 kHz PCM16 audio into fixed 20 ms frames."""
    frames: list[bytes] = []
    for offset in range(0, len(pcm_bytes), frame_bytes):
        chunk = pcm_bytes[offset : offset + frame_bytes]
        if len(chunk) < frame_bytes:
            chunk = chunk + b"\x00" * (frame_bytes - len(chunk))
        frames.append(chunk)
    return frames


def pack_binary_audio_frame(
    turn_id: UUID,
    seq_num: int,
    codec_id: int,
    payload: bytes,
) -> bytes:
    """Pack 21-byte header (16B UUID + 4B seq_num BE + 1B codec_id) + audio payload."""
    return turn_id.bytes + struct.pack(">IB", seq_num, codec_id) + payload


def try_encode_opus_frame(pcm_frame: bytes) -> bytes | None:
    """Encode a 20 ms 24 kHz mono PCM16 frame to a raw Opus packet if opuslib is installed."""
    try:
        import opuslib  # type: ignore[import-not-found]

        enc = opuslib.Encoder(PCM_SAMPLE_RATE, 1, opuslib.APPLICATION_VOIP)
        return bytes(enc.encode(pcm_frame, PCM_FRAME_SAMPLES))
    except Exception:
        return None


async def check_voice_stream_allowed(
    conn: asyncpg.Connection,
    pool: asyncpg.Pool,
    ctx: TenantContext,
    agent_id: UUID,
) -> dict[str, Any] | None:
    """Verify active voice_cloning consent and a ready voice_profiles row."""
    latest = await ConsentRepository().get_latest(conn, ctx, agent_id, "voice_cloning")
    if not is_consent_currently_active(latest):
        await _record_denied_audit(pool, ctx, agent_id, "voice_cloning")
        return None

    profile = await conn.fetchrow(
        """
        SELECT id, provider, language, storage_key
        FROM voice_profiles
        WHERE workspace_id = $1 AND agent_id = $2 AND status = 'ready'
        ORDER BY updated_at DESC
        LIMIT 1
        """,
        ctx.workspace_id,
        agent_id,
    )
    return dict(profile) if profile else None


async def persist_voice_stream_metrics(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    conversation_id: UUID,
    turn_id: UUID,
    language: str,
    provider: str,
    codec: str,
    tts_first_chunk_ms: float,
    tts_rtf: float,
) -> None:
    """Persist server-side streaming TTS metrics under paw_app RLS."""
    await conn.execute(
        """
        INSERT INTO voice_stream_metrics (
            workspace_id, agent_id, conversation_id, turn_id,
            language, provider, codec, tts_first_chunk_ms, tts_rtf
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
        ON CONFLICT (workspace_id, turn_id)
        DO UPDATE SET
            tts_first_chunk_ms = EXCLUDED.tts_first_chunk_ms,
            tts_rtf = EXCLUDED.tts_rtf,
            provider = EXCLUDED.provider,
            codec = EXCLUDED.codec
        """,
        ctx.workspace_id,
        agent_id,
        conversation_id,
        turn_id,
        language,
        provider,
        codec,
        tts_first_chunk_ms,
        tts_rtf,
    )


async def synthesize_clause_pcm16(
    clause_text: str,
    language: str = "en",
    provider: str = "stub",
    reference_storage_key: str | None = None,
) -> bytes:
    """Synthesize 24 kHz mono PCM16 audio via configured TTS_SERVICE_URL or dev stub."""
    tts_url = get_settings().TTS_SERVICE_URL.strip()
    if tts_url and provider != "stub":
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.post(
                f"{tts_url.rstrip('/')}/synthesize",
                json={
                    "text": clause_text,
                    "language": language,
                    "provider": provider,
                    "reference_storage_key": reference_storage_key,
                    "sample_rate_hz": PCM_SAMPLE_RATE,
                },
            )
            res.raise_for_status()
            raw = res.content
            if raw[:4] == b"RIFF":
                with wave.open(io.BytesIO(raw), "rb") as wf:
                    return wf.readframes(wf.getnframes())
            return raw
    return await asyncio.to_thread(synthesize_clause_pcm16_sync, clause_text)


async def synthesize_and_slice_clause(
    clause_text: str,
    codec: str,
    prev_tail: bytes,
    language: str = "en",
    provider: str = "stub",
    reference_storage_key: str | None = None,
) -> tuple[list[bytes], bytes, int]:
    """Synthesize a clause, apply crossfade, and slice into 20 ms frames."""
    raw_pcm = await synthesize_clause_pcm16(
        clause_text,
        language=language,
        provider=provider,
        reference_storage_key=reference_storage_key,
    )
    faded_pcm = crossfade_pcm16(prev_tail, raw_pcm)
    new_tail = faded_pcm[-576:] if len(faded_pcm) >= 576 else faded_pcm
    frames = slice_pcm16_frames(faded_pcm)
    if codec == "opus":
        opus_frames = []
        for f in frames:
            pkt = await asyncio.to_thread(try_encode_opus_frame, f)
            if pkt is None:
                return frames, new_tail, CODEC_PCM_24K
            opus_frames.append(pkt)
        return opus_frames, new_tail, CODEC_OPUS_24K
    return frames, new_tail, CODEC_PCM_24K
