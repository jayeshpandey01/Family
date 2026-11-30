import os
import tempfile
from pathlib import Path
from uuid import uuid4

import asyncpg
import boto3
import cv2
import numpy as np
import pytest
from botocore.client import Config as BotoConfig

from worker.avatar.liveportrait import (
    DeterministicStubPortraitEngine,
    LivePortraitMotionDriver,
    LivePortraitSourceCache,
)
from worker.core.clients import WorkerClients
from worker.jobs.avatar import AvatarReconstructHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


def test_motion_driver_produces_distinct_exp_for_visemes_and_blink() -> None:
    driver = LivePortraitMotionDriver(blink_period_sec=3.0)
    aa_state = driver.step(t_sec=0.5, viseme="viseme_aa", rms_energy=0.6, mood="happy")
    pp_state = driver.step(t_sec=0.5, viseme="viseme_PP", rms_energy=0.05, mood="neutral")
    blink_state = driver.step(t_sec=0.075, viseme="viseme_sil", rms_energy=0.0, mood="neutral")

    assert aa_state.exp_delta.shape == (1, 21, 3)
    assert aa_state.exp_delta[0, 19, 1] > pp_state.exp_delta[0, 19, 1]
    assert blink_state.exp_delta[0, 11, 1] < -0.01
    assert blink_state.retarget_eye[0, 2] < 0.2


@pytest.mark.asyncio
async def test_avatar_reconstruct_liveportrait_caches_npz_and_enforces_consent() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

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
        pytest.skip(f"MinIO not reachable: {exc}")

    user_id, ws_id, agent_id, asset_id, av_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    src_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/portrait.png"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "portrait.png"
            cv2.imwrite(str(img_path), np.full((512, 512, 3), 170, dtype=np.uint8))
            s3.upload_file(str(img_path), TEST_S3_BUCKET, src_key)

        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'LPUser')",
                user_id,
                f"lp-{user_id.hex[:8]}@example.com",
            )
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'LP WS', $2)",
                    ws_id,
                    f"lp-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'LP Agent', $3)",
                    agent_id,
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO agent_consents (workspace_id, agent_id, granted_by_user_id, consent_type, status)
                    VALUES ($1, $2, $3, 'visual_likeness', 'granted')
                    """,
                    ws_id,
                    agent_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                    VALUES ($1, $2, $3, $4, 'photo', $5, 'image/png', 1024, 'validated')
                    """,
                    asset_id,
                    ws_id,
                    agent_id,
                    user_id,
                    src_key,
                )

        handler = AvatarReconstructHandler(
            clients=WorkerClients(db_pool=pool, redis=None, s3=s3),
            s3_bucket=TEST_S3_BUCKET,
            engine=DeterministicStubPortraitEngine(),
        )
        ctx = RedisJobContext(job_id=str(uuid4()), correlation_id="lp-1", attempt=1, redis=None)
        out = await handler.handle(
            ctx,
            {
                "workspace_id": str(ws_id),
                "agent_id": str(agent_id),
                "media_asset_id": str(asset_id),
                "avatar_version_id": str(av_id),
                "mode": "liveportrait_2d",
            },
        )
        assert out["status"] == "ready"
        assert out["mode"] == "liveportrait_2d"

        obj = s3.get_object(Bucket=TEST_S3_BUCKET, Key=out["storage_key"])
        loaded = LivePortraitSourceCache.from_npz_bytes(obj["Body"].read())
        assert loaded.crop_512_bgr.shape == (512, 512, 3)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                row = await conn.fetchrow(
                    "SELECT format, status FROM avatar_versions WHERE id = $1", av_id
                )
                assert row is not None
                assert row["format"] == "liveportrait_2d"
                assert row["status"] == "ready"

                # Revoke visual_likeness consent -> handler must abort
                await conn.execute(
                    """
                    UPDATE agent_consents SET status = 'revoked', revoked_at = NOW()
                    WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = 'visual_likeness'
                    """,
                    ws_id,
                    agent_id,
                )

        with pytest.raises(PermissionError):
            await handler.handle(
                ctx,
                {
                    "workspace_id": str(ws_id),
                    "agent_id": str(agent_id),
                    "media_asset_id": str(asset_id),
                    "mode": "liveportrait_2d",
                },
            )
    finally:
        await pool.close()
