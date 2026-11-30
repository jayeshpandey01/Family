import os
import tempfile
from pathlib import Path
from uuid import uuid4

import asyncpg
import boto3
import cv2
import numpy as np
import pytest
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig

from worker.core.clients import WorkerClients
from worker.jobs.media import MediaIngestHandler
from worker.media_quality import (
    MediaPipeFaceQualityEvaluator,
    QualityGateResult,
    evaluate_video_keyframes,
)
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


def test_mediapipe_evaluator_rejects_dark_and_no_face_images(tmp_path: Path) -> None:
    evaluator = MediaPipeFaceQualityEvaluator()

    # Severely underexposed blank image
    dark_path = tmp_path / "dark.png"
    cv2.imwrite(str(dark_path), np.full((512, 512, 3), 5, dtype=np.uint8))
    dark_res = evaluator.evaluate_image(dark_path)
    assert dark_res.passed is False
    assert "underexposed" in dark_res.rejection_reasons
    assert "no_face_detected" in dark_res.rejection_reasons

    # Low-resolution image
    small_path = tmp_path / "small.png"
    cv2.imwrite(str(small_path), np.full((128, 128, 3), 128, dtype=np.uint8))
    small_res = evaluator.evaluate_image(small_path)
    assert small_res.passed is False
    assert "resolution_below_minimum" in small_res.rejection_reasons


def test_evaluate_video_keyframes_requires_half_passing() -> None:
    class _FakeEval:
        def __init__(self) -> None:
            self._calls = 0

        def evaluate_image(self, image_path: Path) -> QualityGateResult:
            self._calls += 1
            passed = self._calls == 1
            return QualityGateResult(
                passed=passed,
                face_count=1 if passed else 0,
                min_resolution_ok=True,
                lighting_score=120.0,
                sharpness_score=150.0,
                head_pose={"yaw": 0.0, "pitch": 0.0, "roll": 0.0},
                rejection_reasons=[] if passed else ["no_face_detected"],
            )

    res_pass = evaluate_video_keyframes(_FakeEval(), [Path("a.jpg"), Path("b.jpg")], min_pass_ratio=0.5)
    assert res_pass.passed is True

    res_fail = evaluate_video_keyframes(
        _FakeEval(), [Path("a.jpg"), Path("b.jpg"), Path("c.jpg")], min_pass_ratio=0.5
    )
    assert res_fail.passed is False


@pytest.mark.asyncio
async def test_media_ingest_sets_rejected_status_when_quality_gate_fails() -> None:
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
    storage_key = f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/dark.png"

    try:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = Path(tmpdir) / "dark.png"
            cv2.imwrite(str(img_path), np.full((512, 512, 3), 5, dtype=np.uint8))
            s3.upload_file(str(img_path), TEST_S3_BUCKET, storage_key)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'QG Tester')",
                    user_id,
                    f"qg-{user_id.hex[:8]}@example.com",
                )
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'QG WS', $2)",
                    ws_id,
                    f"ws-qg-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'QG Agent', $3)",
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
                    VALUES ($1, $2, $3, $4, 'photo', $5, 'image/png', 1024, 'uploaded')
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
                    VALUES ($1, $2, $3, $4, 'queued', 'qg-corr-1')
                    """,
                    media_job_id,
                    ws_id,
                    agent_id,
                    asset_id,
                )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=s3)
        handler = MediaIngestHandler(clients=clients, s3_bucket=TEST_S3_BUCKET)
        ctx = RedisJobContext(
            job_id="stream-qg-1",
            correlation_id="qg-corr-1",
            attempt=1,
            redis=redis_client,
        )
        res = await handler.handle(
            ctx,
            {
                "media_job_id": str(media_job_id),
                "workspace_id": str(ws_id),
                "agent_id": str(agent_id),
                "media_asset_id": str(asset_id),
            },
        )
        assert res["quality_gate_passed"] is False
        assert res["asset_status"] == "rejected"

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                status_val = await conn.fetchval(
                    "SELECT status FROM media_assets WHERE id = $1", asset_id
                )
                assert status_val == "rejected"
                audit_cnt = await conn.fetchval(
                    "SELECT COUNT(*) FROM audit_logs WHERE action = 'media.quality_rejected' AND resource_id = $1",
                    str(asset_id),
                )
                assert audit_cnt == 1
    finally:
        await pool.close()
        await redis_client.aclose()
