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
from worker.core.config import WorkerSettings
from worker.jobs.voice import VoiceProfilePrepareHandler, VoiceSynthesizeHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


def _create_ref_wav(path: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=2", str(path)],
        check=True,
        capture_output=True,
    )


@pytest.mark.asyncio
async def test_voice_profile_prepare_and_synthesize_end_to_end() -> None:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")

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

    user_id, ws_id, agent_id, asset_id, profile_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    prep_job_id, synth_job_id = uuid4(), uuid4()
    src_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/ref_raw.wav"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            wav_path = Path(tmpdir) / "ref_raw.wav"
            _create_ref_wav(wav_path)
            s3.upload_file(str(wav_path), TEST_S3_BUCKET, src_key)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Voice Worker')",
                    user_id,
                    f"vw-{user_id.hex[:8]}@example.com",
                )
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'VW WS', $2)",
                    ws_id,
                    f"ws-vw-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'VW Agent', $3)",
                    agent_id,
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status)
                    VALUES ($1, $2, $3, 'voice_cloning', 'granted')
                    """,
                    ws_id,
                    agent_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                    VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 1024, 'validated')
                    """,
                    asset_id,
                    ws_id,
                    agent_id,
                    user_id,
                    src_key,
                )
                await conn.execute(
                    """
                    INSERT INTO voice_profiles (id, workspace_id, agent_id, storage_key, status, reference_media_asset_id, reference_text, language, provider)
                    VALUES ($1, $2, $3, $4, 'preparing', $5, 'Hello reference', 'en', 'stub')
                    """,
                    profile_id,
                    ws_id,
                    agent_id,
                    f"workspaces/{ws_id}/agents/{agent_id}/voice/profiles/{profile_id}/ref.wav",
                    asset_id,
                )
                await conn.execute(
                    """
                    INSERT INTO voice_jobs (id, workspace_id, agent_id, voice_profile_id, requested_by_user_id, job_type, provider, language, correlation_id)
                    VALUES ($1, $2, $3, $4, $5, 'voice.profile_prepare', 'stub', 'en', 'vw-corr-1')
                    """,
                    prep_job_id,
                    ws_id,
                    agent_id,
                    profile_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO voice_jobs (id, workspace_id, agent_id, voice_profile_id, requested_by_user_id, job_type, provider, language, input_text, correlation_id)
                    VALUES ($1, $2, $3, $4, $5, 'voice.synthesize', 'stub', 'hi', 'नमस्ते, यह एक परीक्षण है।', 'vw-corr-2')
                    """,
                    synth_job_id,
                    ws_id,
                    agent_id,
                    profile_id,
                    user_id,
                )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=s3)
        ctx = RedisJobContext(job_id="j1", correlation_id="vw-corr", attempt=1, redis=redis_client)

        prep_handler = VoiceProfilePrepareHandler(clients=clients, s3_bucket=TEST_S3_BUCKET)
        prep_res = await prep_handler.handle(
            ctx,
            {
                "voice_job_id": str(prep_job_id),
                "workspace_id": str(ws_id),
                "agent_id": str(agent_id),
                "voice_profile_id": str(profile_id),
                "reference_media_asset_id": str(asset_id),
            },
        )
        assert prep_res["status"] == "completed"
        assert prep_res["duration_ms"] >= 1900

        synth_handler = VoiceSynthesizeHandler(
            clients=clients,
            s3_bucket=TEST_S3_BUCKET,
            settings=WorkerSettings(TTS_BACKEND="stub"),
        )
        synth_res = await synth_handler.handle(
            ctx,
            {
                "voice_job_id": str(synth_job_id),
                "workspace_id": str(ws_id),
                "agent_id": str(agent_id),
                "voice_profile_id": str(profile_id),
            },
        )
        assert synth_res["status"] == "completed"
        assert synth_res["rtf"] >= 0.0
        assert synth_res["ttfa_ms"] >= 0.0

        head = s3.head_object(Bucket=TEST_S3_BUCKET, Key=synth_res["output_storage_key"])
        assert head["ContentLength"] > 44

        # Revoke consent and verify pre-flight abort
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    """
                    INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status, revoked_at)
                    VALUES ($1, $2, $3, 'voice_cloning', 'revoked', NOW())
                    """,
                    ws_id,
                    agent_id,
                    user_id,
                )

        blocked_res = await synth_handler.handle(
            ctx,
            {
                "voice_job_id": str(synth_job_id),
                "workspace_id": str(ws_id),
                "agent_id": str(agent_id),
                "voice_profile_id": str(profile_id),
            },
        )
        assert blocked_res["status"] == "failed"
        assert blocked_res["reason"] == "consent_revoked"
    finally:
        await pool.close()
        await redis_client.aclose()
