import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import asyncpg
import boto3
import pytest
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig

from worker.asr.alignment import SpeakerTurn, assign_speaker_label
from worker.asr.faster_whisper_adapter import FasterWhisperTranscriber
from worker.core.clients import WorkerClients
from worker.jobs.media import MediaIngestHandler, TranscriptSegmentInput
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


@pytest.mark.asyncio
async def test_faster_whisper_transcriber_maps_words_confidence_and_diarization(
    tmp_path: Path,
) -> None:
    fake_model = MagicMock()
    seg1 = SimpleNamespace(
        start=0.0,
        end=1.5,
        text=" Hello world ",
        avg_logprob=-0.2,
        words=[
            SimpleNamespace(word="Hello", start=0.0, end=0.7, probability=0.95),
            SimpleNamespace(word="world", start=0.7, end=1.5, probability=0.92),
        ],
    )
    seg2 = SimpleNamespace(
        start=1.6,
        end=3.0,
        text=" नमस्ते ",
        avg_logprob=-0.1,
        language="hi",
        words=[
            SimpleNamespace(word="नमस्ते", start=1.6, end=3.0, probability=0.89),
        ],
    )
    fake_model.transcribe.return_value = (iter([seg1, seg2]), SimpleNamespace(language="en"))

    class _FakeDiarizer:
        async def diarize(self, audio_path: Path) -> list[SpeakerTurn]:
            return [
                SpeakerTurn(start_ms=0, end_ms=1550, speaker_label="speaker_0"),
                SpeakerTurn(start_ms=1550, end_ms=3200, speaker_label="speaker_1"),
            ]

    transcriber = FasterWhisperTranscriber(
        diarizer=_FakeDiarizer(),
        model_instance=fake_model,
    )
    audio_file = tmp_path / "dummy.wav"
    audio_file.write_bytes(b"RIFF")

    segments = await transcriber.transcribe(audio_file)
    assert len(segments) == 2

    assert segments[0].start_ms == 0
    assert segments[0].end_ms == 1500
    assert segments[0].language == "en"
    assert segments[0].speaker_label == "speaker_0"
    assert 0.8 <= (segments[0].confidence or 0.0) <= 0.85
    assert len(segments[0].words) == 2
    assert segments[0].words[0]["word"] == "Hello"

    assert segments[1].start_ms == 1600
    assert segments[1].end_ms == 3000
    assert segments[1].language == "hi"
    assert segments[1].speaker_label == "speaker_1"

    assert assign_speaker_label(100, 400, []) == "speaker_0"


def _create_wav(wav_path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=2", str(wav_path)],
        check=True,
        capture_output=True,
    )


@pytest.mark.asyncio
async def test_media_ingest_persists_multilang_words_without_duplicates() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe not installed")

    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    redis_client = aioredis.from_url(TEST_REDIS_URL, decode_responses=True)
    try:
        await redis_client.ping()
    except Exception as exc:
        await pool.close()
        await redis_client.aclose()
        pytest.skip(f"Redis not reachable: {exc}")

    s3 = boto3.client(
        "s3",
        endpoint_url=TEST_S3_ENDPOINT,
        aws_access_key_id="minioadmin",
        aws_secret_access_key="minioadmin",
        region_name="us-east-1",
        config=BotoConfig(signature_version="s3v4"),
    )
    try:
        s3.head_bucket(Bucket=TEST_S3_BUCKET)
    except Exception as exc:
        await pool.close()
        await redis_client.aclose()
        pytest.skip(f"MinIO not reachable: {exc}")

    class _MultiLangTranscriber:
        async def transcribe(self, audio_path: Path) -> list[TranscriptSegmentInput]:
            return [
                TranscriptSegmentInput(
                    start_ms=0,
                    end_ms=1200,
                    speaker_label="speaker_0",
                    language="hi",
                    text="नमस्ते",
                    confidence=0.91,
                    words=[{"word": "नमस्ते", "start_ms": 0, "end_ms": 1200, "probability": 0.91}],
                ),
                TranscriptSegmentInput(
                    start_ms=1300,
                    end_ms=2500,
                    speaker_label="speaker_1",
                    language="en",
                    text="welcome home",
                    confidence=0.96,
                    words=[
                        {"word": "welcome", "start_ms": 1300, "end_ms": 1900, "probability": 0.97},
                        {"word": "home", "start_ms": 1900, "end_ms": 2500, "probability": 0.95},
                    ],
                ),
            ]

    user_id, ws_id, agent_id, asset_id, media_job_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    storage_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/audio.wav"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = Path(tmpdir) / "audio.wav"
            _create_wav(wav_path)
            s3.upload_file(str(wav_path), TEST_S3_BUCKET, storage_key)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'ASR Tester')",
                    user_id,
                    f"asr-{user_id.hex[:8]}@example.com",
                )
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'ASR WS', $2)",
                    ws_id,
                    f"ws-asr-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'ASR Agent', $3)",
                    agent_id,
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status)
                    VALUES ($1, $2, $3, 'memory_ingestion', 'granted')
                    """,
                    ws_id,
                    agent_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                    VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 1024, 'uploaded')
                    """,
                    asset_id,
                    ws_id,
                    agent_id,
                    user_id,
                    storage_key,
                )
                await conn.execute(
                    """
                    INSERT INTO media_jobs (id, workspace_id, agent_id, media_asset_id, status, correlation_id)
                    VALUES ($1, $2, $3, $4, 'queued', 'asr-corr-1')
                    """,
                    media_job_id,
                    ws_id,
                    agent_id,
                    asset_id,
                )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=s3)
        handler = MediaIngestHandler(
            clients=clients,
            s3_bucket=TEST_S3_BUCKET,
            transcriber=_MultiLangTranscriber(),
        )
        ctx = RedisJobContext(
            job_id="stream-asr-1", correlation_id="asr-corr-1", attempt=1, redis=redis_client
        )
        payload = {
            "media_job_id": str(media_job_id),
            "workspace_id": str(ws_id),
            "agent_id": str(agent_id),
            "media_asset_id": str(asset_id),
        }

        res1 = await handler.handle(ctx, payload)
        res2 = await handler.handle(ctx, payload)
        assert res1["segment_count"] == 2
        assert res2["segment_count"] == 2

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                rows = await conn.fetch(
                    """
                    SELECT speaker_label, language, words
                    FROM transcript_segments
                    WHERE media_asset_id = $1
                    ORDER BY start_ms ASC
                    """,
                    asset_id,
                )
                assert len(rows) == 2
                assert rows[0]["language"] == "hi"
                assert rows[1]["language"] == "en"
                words_1 = (
                    json.loads(rows[1]["words"])
                    if isinstance(rows[1]["words"], str)
                    else rows[1]["words"]
                )
                assert len(words_1) == 2
    finally:
        await pool.close()
        await redis_client.aclose()
