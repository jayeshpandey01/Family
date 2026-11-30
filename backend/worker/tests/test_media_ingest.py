import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

import asyncpg
import boto3
import pytest
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig

from worker.core.clients import WorkerClients
from worker.jobs.media import MediaIngestHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


def _create_synthetic_mp4(path: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=3:size=320x240:rate=10",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
        capture_output=True,
    )


@pytest.mark.asyncio
async def test_media_ingest_extracts_audio_keyframes_and_transcript_idempotently() -> None:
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

    user_id = uuid4()
    ws_id = uuid4()
    agent_id = uuid4()
    asset_id = uuid4()
    media_job_id = uuid4()
    storage_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/sample.mp4"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            mp4_path = Path(tmpdir) / "sample.mp4"
            _create_synthetic_mp4(mp4_path)
            s3.upload_file(str(mp4_path), TEST_S3_BUCKET, storage_key)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Ingest Tester')",
                    user_id,
                    f"ingest-{user_id.hex[:8]}@example.com",
                )
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'Ingest WS', $2)",
                    ws_id,
                    f"ws-ing-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'Ingest Agent', $3)",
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
                    VALUES ($1, $2, $3, $4, 'video', $5, 'video/mp4', 1024, 'uploaded')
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
                    VALUES ($1, $2, $3, $4, 'queued', 'ingest-corr-1')
                    """,
                    media_job_id,
                    ws_id,
                    agent_id,
                    asset_id,
                )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=s3)
        handler = MediaIngestHandler(clients=clients, s3_bucket=TEST_S3_BUCKET, max_keyframes=10)
        ctx = RedisJobContext(
            job_id="stream-ing-1",
            correlation_id="ingest-corr-1",
            attempt=1,
            redis=redis_client,
        )
        payload = {
            "media_job_id": str(media_job_id),
            "workspace_id": str(ws_id),
            "agent_id": str(agent_id),
            "media_asset_id": str(asset_id),
        }

        res = await handler.handle(ctx, payload)
        assert res["status"] == "completed"
        assert res["frame_count"] >= 1
        assert res["segment_count"] == 1
        assert res["extracted_audio_key"] is not None

        # Verify extracted WAV exists in MinIO
        head = s3.head_object(Bucket=TEST_S3_BUCKET, Key=res["extracted_audio_key"])
        assert head["ContentLength"] > 44

        # Verify idempotency: running a second time does not duplicate frames/segments
        res2 = await handler.handle(ctx, payload)
        assert res2["frame_count"] == res["frame_count"]

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                frame_cnt = await conn.fetchval(
                    "SELECT COUNT(*) FROM media_frames WHERE media_asset_id = $1",
                    asset_id,
                )
                seg_cnt = await conn.fetchval(
                    "SELECT COUNT(*) FROM transcript_segments WHERE media_asset_id = $1",
                    asset_id,
                )
                assert frame_cnt == res["frame_count"]
                assert seg_cnt == 1

                # Revoke consent and verify handler blocks gracefully
                await conn.execute(
                    """
                    INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status, revoked_at)
                    VALUES ($1, $2, $3, 'memory_ingestion', 'revoked', NOW())
                    """,
                    ws_id,
                    agent_id,
                    user_id,
                )

        blocked_res = await handler.handle(ctx, payload)
        assert blocked_res["status"] == "failed"
        assert blocked_res["reason"] == "consent_revoked"
    finally:
        await pool.close()
        await redis_client.aclose()
