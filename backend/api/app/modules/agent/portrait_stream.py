import asyncio
import math
import struct
from uuid import UUID

import asyncpg

from app.core.consent import _record_denied_audit, is_consent_currently_active
from app.core.db import TenantContext
from app.core.repository import ConsentRepository

CODEC_WEBP_512 = 0x03
CODEC_JPEG_512 = 0x04


def pack_binary_video_frame(
    turn_id: UUID,
    seq_num: int,
    codec_id: int,
    pts_ms: int,
    payload: bytes,
) -> bytes:
    """Pack 25-byte header (16B UUID + 4B seq BE + 1B codec_id + 4B pts_ms BE) + frame bytes."""
    return turn_id.bytes + struct.pack(">IBI", seq_num, codec_id, max(pts_ms, 0)) + payload


async def check_visual_likeness_allowed(
    conn: asyncpg.Connection,
    pool: asyncpg.Pool,
    ctx: TenantContext,
    agent_id: UUID,
) -> bool:
    """Verify active visual_likeness consent before streaming 2D portrait frames."""
    latest = await ConsentRepository().get_latest(conn, ctx, agent_id, "visual_likeness")
    if not is_consent_currently_active(latest):
        await _record_denied_audit(pool, ctx, agent_id, "visual_likeness")
        return False
    return True


def _render_stub_portrait_sync(pts_ms: int, is_speaking: bool, codec: str) -> bytes:
    """Generate a lightweight 512x512 WebP/JPEG fallback portrait frame in CI/dev."""
    try:
        import cv2  # type: ignore[import-not-found]
        import numpy as np  # type: ignore[import-not-found]

        img = np.full((512, 512, 3), (24, 30, 46), dtype=np.uint8)
        cv2.circle(img, (256, 256), 140, (215, 185, 165), -1)
        t = pts_ms / 1000.0
        blink = 1 if (t % 3.2) < 0.14 else 0
        eye_h = 2 if blink else 10
        cv2.ellipse(img, (196, 210), (18, eye_h), 0, 0, 360, (35, 35, 45), -1)
        cv2.ellipse(img, (316, 210), (18, eye_h), 0, 0, 360, (35, 35, 45), -1)
        mouth_h = int(4 + (14 * abs(math.sin(t * 10.0)) if is_speaking else 1))
        cv2.ellipse(img, (256, 336), (34, mouth_h), 0, 0, 360, (90, 50, 60), -1)
        ext = ".webp" if codec == "webp" else ".jpg"
        ok, buf = cv2.imencode(ext, img)
        if ok:
            return buf.tobytes()
    except ImportError:
        pass

    # Minimal valid WebP/JPEG byte signature fallback when OpenCV is absent in API container
    if codec == "webp":
        return b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x10\x00\x00\x9d\x01\x2a\x00\x02\x00\x02\x00"
    return b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"


async def render_stub_portrait_frame(pts_ms: int, is_speaking: bool, codec: str = "webp") -> bytes:
    return await asyncio.to_thread(_render_stub_portrait_sync, pts_ms, is_speaking, codec)
