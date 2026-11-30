import math
import re
import struct

PCM_SAMPLE_RATE = 24000
PCM_FRAME_SAMPLES = 480  # 20 ms at 24 kHz
PCM_FRAME_BYTES = PCM_FRAME_SAMPLES * 2  # 960 bytes (int16 mono)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[।.?!])\s+")


class ClauseChunker:
    """Buffers streaming LLM text deltas and flushes speakable clauses on punctuation."""

    def __init__(self, min_clause_chars: int = 24) -> None:
        self._min_clause_chars = min_clause_chars
        self._buffer = ""

    def push(self, delta: str) -> list[str]:
        if not delta:
            return []
        self._buffer += delta
        flushed: list[str] = []

        # Flush on hard sentence boundaries (Hindi danda, ., ?, !)
        parts = _SENTENCE_SPLIT_RE.split(self._buffer)
        if len(parts) > 1:
            for part in parts[:-1]:
                cleaned = part.strip()
                if cleaned:
                    flushed.append(cleaned)
            self._buffer = parts[-1]

        # Flush on comma once buffer reaches min_clause_chars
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


def crossfade_pcm16(prev_pcm: bytes, next_pcm: bytes, fade_samples: int = 288) -> bytes:
    """Apply a raised-cosine overlap-add crossfade (12 ms at 24 kHz) between adjacent clauses."""
    if not prev_pcm:
        return next_pcm
    if not next_pcm:
        return prev_pcm

    prev_samples = len(prev_pcm) // 2
    next_samples = len(next_pcm) // 2
    n = min(fade_samples, prev_samples, next_samples)
    if n <= 0:
        return prev_pcm + next_pcm

    tail_vals = struct.unpack(f"<{n}h", prev_pcm[-n * 2 :])
    head_vals = struct.unpack(f"<{n}h", next_pcm[: n * 2])

    blended = bytearray()
    for i in range(n):
        alpha = 0.5 * (1.0 - math.cos(math.pi * (i + 1) / (n + 1)))
        val = round((1.0 - alpha) * tail_vals[i] + alpha * head_vals[i])
        val = max(-32768, min(32767, val))
        blended.extend(struct.pack("<h", val))

    return prev_pcm[: -n * 2] + bytes(blended) + next_pcm[n * 2 :]


def slice_pcm16_frames(pcm_bytes: bytes, frame_bytes: int = PCM_FRAME_BYTES) -> list[bytes]:
    """Slice raw 24 kHz pcm_s16le audio into fixed 20 ms frames (zero-padded final frame)."""
    if not pcm_bytes:
        return []
    frames: list[bytes] = []
    for offset in range(0, len(pcm_bytes), frame_bytes):
        chunk = pcm_bytes[offset : offset + frame_bytes]
        if len(chunk) < frame_bytes:
            chunk = chunk + b"\x00" * (frame_bytes - len(chunk))
        frames.append(chunk)
    return frames
