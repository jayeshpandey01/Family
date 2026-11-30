import asyncio
import json
import re
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from worker.core.clients import WorkerClients
from worker.core.logging import get_logger
from worker.media_quality import (
    FaceQualityEvaluator,
    MediaPipeFaceQualityEvaluator,
    QualityGateResult,
    evaluate_video_keyframes,
)
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)

_SHOWINFO_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")


@dataclass(frozen=True)
class TranscriptSegmentInput:
    start_ms: int
    end_ms: int
    speaker_label: str
    language: str
    text: str
    confidence: float | None = None
    words: list[dict[str, Any]] = field(default_factory=list)


class TranscriberProtocol(Protocol):
    """Pluggable ASR adapter interface for faster-whisper or CPU test fallback."""

    async def transcribe(self, audio_path: Path) -> list[TranscriptSegmentInput]: ...


class DeterministicStubTranscriber:
    """CPU-safe fallback transcriber when faster-whisper is not enabled."""

    async def transcribe(self, audio_path: Path) -> list[TranscriptSegmentInput]:
        size = audio_path.stat().st_size if audio_path.exists() else 0
        # 16 kHz mono 16-bit PCM = 32,000 bytes/sec (after 44-byte WAV header)
        pcm_bytes = max(size - 44, 0)
        duration_ms = max(int((pcm_bytes / 32000.0) * 1000), 100)
        return [
            TranscriptSegmentInput(
                start_ms=0,
                end_ms=duration_ms,
                speaker_label="speaker_0",
                language="en",
                text="[audio extracted; faster-whisper disabled in stub mode]",
                confidence=1.0,
                words=[],
            )
        ]


def _probe_media_sync(input_path: Path) -> dict[str, Any]:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(input_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    info = json.loads(proc.stdout)
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    duration_sec = float(fmt.get("duration") or 0.0)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    return {
        "duration_ms": int(duration_sec * 1000),
        "has_audio": has_audio,
        "has_video": video_stream is not None,
        "width": int(video_stream.get("width", 0)) if video_stream else 0,
        "height": int(video_stream.get("height", 0)) if video_stream else 0,
    }


def _extract_audio_16k_mono_sync(input_path: Path, output_wav: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(output_wav),
        ],
        capture_output=True,
        check=True,
    )


def _jpeg_dimensions_and_sharpness(jpeg_path: Path) -> tuple[int, int, float]:
    """Read JPEG dimensions from SOF marker and compute a lightweight byte-entropy proxy."""
    data = jpeg_path.read_bytes()
    width, height = 0, 0
    idx = 2
    while idx + 9 < len(data):
        if data[idx] != 0xFF:
            break
        marker = data[idx + 1]
        if marker in (0xC0, 0xC2):
            height, width = struct.unpack(">HH", data[idx + 5 : idx + 9])
            break
        seg_len = struct.unpack(">H", data[idx + 2 : idx + 4])[0]
        idx += 2 + seg_len
    # Lightweight sharpness/detail proxy based on compressed byte density
    pixels = max(width * height, 1)
    sharpness = round((len(data) / pixels) * 100.0, 4)
    return width, height, sharpness


def _extract_keyframes_sync(
    input_path: Path,
    frames_dir: Path,
    max_keyframes: int,
) -> list[dict[str, Any]]:
    frames_dir.mkdir(parents=True, exist_ok=True)
    # Scene change detection + periodic fallback (at least 1 frame every 2s)
    vf = "select='gt(scene,0.3)+isnan(prev_selected_t)+gte(t-prev_selected_t,2.0)',showinfo"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-vf",
            vf,
            "-fps_mode",
            "vfr",
            "-frames:v",
            str(max_keyframes),
            "-q:v",
            "3",
            str(frames_dir / "frame_%04d.jpg"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    timestamps_ms = [int(float(m) * 1000) for m in _SHOWINFO_PTS_TIME_RE.findall(proc.stderr)]
    frame_files = sorted(frames_dir.glob("frame_*.jpg"))

    frames: list[dict[str, Any]] = []
    for idx, fpath in enumerate(frame_files):
        ts_ms = timestamps_ms[idx] if idx < len(timestamps_ms) else idx * 2000
        w, h, sharpness = _jpeg_dimensions_and_sharpness(fpath)
        frames.append(
            {
                "frame_index": idx,
                "timestamp_ms": ts_ms,
                "path": fpath,
                "width": w,
                "height": h,
                "sharpness_score": sharpness,
            }
        )
    return frames


class MediaIngestHandler:
    """Extracts 16 kHz mono WAV audio, keyframes, and transcript provenance."""

    job_type = "media.ingest"

    def __init__(
        self,
        clients: WorkerClients,
        s3_bucket: str,
        max_keyframes: int = 60,
        transcriber: TranscriberProtocol | None = None,
        quality_evaluator: FaceQualityEvaluator | None = None,
    ) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket
        self._max_keyframes = max_keyframes
        self._transcriber: TranscriberProtocol = transcriber or DeterministicStubTranscriber()
        self._quality_evaluator: FaceQualityEvaluator = (
            quality_evaluator or MediaPipeFaceQualityEvaluator()
        )

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        media_job_id = UUID(payload["media_job_id"])
        workspace_id = UUID(payload["workspace_id"])
        agent_id = UUID(payload["agent_id"])
        media_asset_id = UUID(payload["media_asset_id"])

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )
                consent = await conn.fetchrow(
                    """
                    SELECT status, revoked_at FROM agent_consents
                    WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = 'memory_ingestion'
                    ORDER BY granted_at DESC, id DESC
                    LIMIT 1
                    """,
                    workspace_id,
                    agent_id,
                )
                if consent is None or consent["status"] != "granted" or consent["revoked_at"] is not None:
                    await conn.execute(
                        """
                        UPDATE media_jobs
                        SET status = 'failed', error_message = 'consent_revoked', completed_at = NOW()
                        WHERE workspace_id = $1 AND id = $2
                        """,
                        workspace_id,
                        media_job_id,
                    )
                    logger.warning("media_ingest_blocked_consent", media_job_id=str(media_job_id))
                    return {"status": "failed", "reason": "consent_revoked"}

                asset = await conn.fetchrow(
                    """
                    SELECT id, asset_type, storage_key
                    FROM media_assets
                    WHERE workspace_id = $1 AND id = $2 AND deleted_at IS NULL
                    """,
                    workspace_id,
                    media_asset_id,
                )
                if asset is None:
                    raise RuntimeError(f"Media asset {media_asset_id} not found")

                await conn.execute(
                    """
                    UPDATE media_jobs
                    SET status = 'running', started_at = COALESCE(started_at, NOW())
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    media_job_id,
                )

        asset_type = str(asset["asset_type"])
        storage_key = str(asset["storage_key"])

        with tempfile.TemporaryDirectory(prefix="paw_ingest_") as tmpdir:
            tmp_path = Path(tmpdir)
            ext = Path(storage_key).suffix or ".bin"
            local_input = tmp_path / f"input{ext}"

            await ctx.heartbeat({"stage": "downloading"})
            await asyncio.to_thread(
                self._clients.s3.download_file,
                self._s3_bucket,
                storage_key,
                str(local_input),
            )

            probe = await asyncio.to_thread(_probe_media_sync, local_input)
            extracted_audio_key: str | None = None
            segments: list[TranscriptSegmentInput] = []
            uploaded_frames: list[dict[str, Any]] = []
            frame_paths: list[Path] = []

            if asset_type in ("video", "audio") and probe["has_audio"]:
                await ctx.heartbeat({"stage": "extracting_audio"})
                local_wav = tmp_path / "audio_16k_mono.wav"
                await asyncio.to_thread(_extract_audio_16k_mono_sync, local_input, local_wav)
                extracted_audio_key = (
                    f"workspaces/{workspace_id}/agents/{agent_id}/media/{media_asset_id}/derived/audio_16k_mono.wav"
                )
                await asyncio.to_thread(
                    self._clients.s3.upload_file,
                    str(local_wav),
                    self._s3_bucket,
                    extracted_audio_key,
                    ExtraArgs={"ContentType": "audio/wav"},
                )

                await ctx.heartbeat({"stage": "transcribing"})
                segments = await self._transcriber.transcribe(local_wav)

            if asset_type == "video" and probe["has_video"]:
                await ctx.heartbeat({"stage": "extracting_keyframes"})
                frames = await asyncio.to_thread(
                    _extract_keyframes_sync,
                    local_input,
                    tmp_path / "frames",
                    self._max_keyframes,
                )
                for f in frames:
                    frame_key = (
                        f"workspaces/{workspace_id}/agents/{agent_id}/frames/{media_asset_id}/"
                        f"frame_{f['frame_index']:04d}_{f['timestamp_ms']}ms.jpg"
                    )
                    await asyncio.to_thread(
                        self._clients.s3.upload_file,
                        str(f["path"]),
                        self._s3_bucket,
                        frame_key,
                        ExtraArgs={"ContentType": "image/jpeg"},
                    )
                    frame_paths.append(f["path"])
                    uploaded_frames.append(
                        {
                            "frame_index": f["frame_index"],
                            "timestamp_ms": f["timestamp_ms"],
                            "storage_key": frame_key,
                            "width": f["width"] or probe["width"],
                            "height": f["height"] or probe["height"],
                            "sharpness_score": f["sharpness_score"],
                        }
                    )

            quality_gate: QualityGateResult | None = None
            if asset_type == "photo":
                await ctx.heartbeat({"stage": "quality_gate_photo"})
                quality_gate = await asyncio.to_thread(
                    self._quality_evaluator.evaluate_image, local_input
                )
            elif asset_type == "video":
                await ctx.heartbeat({"stage": "quality_gate_video"})
                quality_gate = await asyncio.to_thread(
                    evaluate_video_keyframes, self._quality_evaluator, frame_paths
                )

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )

                # Idempotency: clear prior frames/segments for this asset before inserting
                await conn.execute(
                    "DELETE FROM media_frames WHERE workspace_id = $1 AND media_asset_id = $2",
                    workspace_id,
                    media_asset_id,
                )
                await conn.execute(
                    "DELETE FROM transcript_segments WHERE workspace_id = $1 AND media_asset_id = $2",
                    workspace_id,
                    media_asset_id,
                )

                for uf in uploaded_frames:
                    await conn.execute(
                        """
                        INSERT INTO media_frames (
                            workspace_id, agent_id, media_asset_id, frame_index,
                            timestamp_ms, storage_key, width, height, sharpness_score
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                        """,
                        workspace_id,
                        agent_id,
                        media_asset_id,
                        uf["frame_index"],
                        uf["timestamp_ms"],
                        uf["storage_key"],
                        uf["width"],
                        uf["height"],
                        uf["sharpness_score"],
                    )

                for seg in segments:
                    start_ms = max(0, seg.start_ms)
                    end_ms = max(start_ms, seg.end_ms)
                    await conn.execute(
                        """
                        INSERT INTO transcript_segments (
                            workspace_id, agent_id, media_asset_id, speaker_label,
                            language, start_ms, end_ms, text, confidence, words
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
                        """,
                        workspace_id,
                        agent_id,
                        media_asset_id,
                        seg.speaker_label,
                        seg.language,
                        start_ms,
                        end_ms,
                        seg.text,
                        seg.confidence,
                        json.dumps(seg.words),
                    )

                quality_meta: dict[str, Any] = {
                    "duration_ms": probe["duration_ms"],
                    "has_audio": probe["has_audio"],
                    "has_video": probe["has_video"],
                    "frame_count": len(uploaded_frames),
                    "segment_count": len(segments),
                }
                gate_passed = True
                if quality_gate is not None:
                    quality_meta["quality_gate"] = quality_gate.to_dict()
                    gate_passed = quality_gate.passed

                asset_status = "validated" if gate_passed else "rejected"
                audit_action = (
                    "media.quality_validated" if gate_passed else "media.quality_rejected"
                )
                await conn.execute(
                    """
                    UPDATE media_assets
                    SET status = $3, quality_metadata = $4::jsonb, updated_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    media_asset_id,
                    asset_status,
                    json.dumps(quality_meta),
                )
                await conn.execute(
                    """
                    UPDATE media_jobs
                    SET status = 'completed',
                        extracted_audio_key = $3,
                        frame_count = $4,
                        segment_count = $5,
                        duration_ms = $6,
                        completed_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    media_job_id,
                    extracted_audio_key,
                    len(uploaded_frames),
                    len(segments),
                    probe["duration_ms"],
                )
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, $2, 'media_asset', $3, $4, $5::jsonb)
                    """,
                    workspace_id,
                    audit_action,
                    str(media_asset_id),
                    ctx.correlation_id,
                    json.dumps(quality_meta),
                )

        logger.info(
            "media_ingest_completed",
            media_job_id=str(media_job_id),
            frame_count=len(uploaded_frames),
            segment_count=len(segments),
            quality_gate_passed=gate_passed,
        )
        return {
            "status": "completed",
            "quality_gate_passed": gate_passed,
            "asset_status": asset_status,
            "extracted_audio_key": extracted_audio_key,
            "frame_count": len(uploaded_frames),
            "segment_count": len(segments),
            "duration_ms": probe["duration_ms"],
        }
