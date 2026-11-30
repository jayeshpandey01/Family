import os
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import boto3
import httpx
import pytest
from botocore.client import Config as BotoConfig

from app.core.migrations import apply_migrations
from app.main import create_app

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


@pytest.mark.asyncio
async def test_canonical_uploads_validation_magic_bytes_and_avatar_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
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

    monkeypatch.setenv("S3_ENDPOINT", TEST_S3_ENDPOINT)
    monkeypatch.setenv("S3_PUBLIC_ENDPOINT", TEST_S3_ENDPOINT)
    from app.core.config import get_settings

    get_settings.cache_clear()
    await apply_migrations(pool)

    app = create_app()
    redis_mock = AsyncMock()
    redis_mock.get = AsyncMock(return_value=None)
    redis_mock.xadd = AsyncMock(return_value="1-0")
    redis_mock.hset = AsyncMock(return_value=1)
    redis_mock.set = AsyncMock(return_value=True)
    app.state.clients = SimpleNamespace(db_pool=pool, redis=redis_mock, s3=s3)

    user_id = uuid4()
    slug = f"ws-canon-{uuid4().hex[:8]}"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Canon Tester')",
                user_id,
                f"canon-{user_id.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Canon WS", "slug": slug},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "Canon Agent"},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()

            headers = {"X-User-Id": str(user_id), "X-Workspace-Id": ws["id"]}

            # Grant visual_likeness for avatar purpose
            await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={"consent_type": "visual_likeness", "status": "granted"},
                headers={"X-User-Id": str(user_id)},
            )

            # 1. Disallowed MIME type -> 422
            bad_mime = await client.post(
                "/v1/uploads/init",
                json={
                    "agent_id": agent["id"],
                    "asset_type": "photo",
                    "purpose": "avatar",
                    "filename": "script.exe",
                    "mime_type": "application/octet-stream",
                    "byte_size": 100,
                },
                headers=headers,
            )
            assert bad_mime.status_code == 422

            # 2. Oversized photo (>25MB) -> 422
            too_big = await client.post(
                "/v1/uploads/init",
                json={
                    "agent_id": agent["id"],
                    "asset_type": "photo",
                    "purpose": "avatar",
                    "filename": "huge.png",
                    "mime_type": "image/png",
                    "byte_size": 30 * 1024 * 1024,
                },
                headers=headers,
            )
            assert too_big.status_code == 422

            # 3. Spoofed magic bytes on /v1/uploads/complete -> 422
            spoof_init = (
                await client.post(
                    "/v1/uploads/init",
                    json={
                        "agent_id": agent["id"],
                        "asset_type": "photo",
                        "purpose": "avatar",
                        "filename": "spoof.png",
                        "mime_type": "image/png",
                        "byte_size": 16,
                    },
                    headers=headers,
                )
            ).json()
            async with httpx.AsyncClient() as http:
                await http.put(
                    spoof_init["upload_url"],
                    content=b"NOT_A_PNG_FILE_1",
                    headers={"Content-Type": "image/png"},
                )
            spoof_complete = await client.post(
                "/v1/uploads/complete",
                json={"agent_id": agent["id"], "asset_id": spoof_init["asset_id"]},
                headers=headers,
            )
            assert spoof_complete.status_code == 422

            # 4. Valid PNG magic bytes -> 200 & queued media_job visible in GET /v1/media/jobs
            valid_init = (
                await client.post(
                    "/v1/uploads/init",
                    json={
                        "agent_id": agent["id"],
                        "asset_type": "photo",
                        "purpose": "avatar",
                        "filename": "valid.png",
                        "mime_type": "image/png",
                        "byte_size": 24,
                    },
                    headers=headers,
                )
            ).json()
            async with httpx.AsyncClient() as http:
                await http.put(
                    valid_init["upload_url"],
                    content=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01",
                    headers={"Content-Type": "image/png"},
                )
            valid_complete = await client.post(
                "/v1/uploads/complete",
                json={"agent_id": agent["id"], "asset_id": valid_init["asset_id"]},
                headers=headers,
            )
            assert valid_complete.status_code == 200

            jobs_resp = await client.get(
                f"/v1/media/jobs?agent_id={agent['id']}&status_filter=queued",
                headers=headers,
            )
            assert jobs_resp.status_code == 200
            assert len(jobs_resp.json()) >= 1

            # 5. avatar/build blocks unvalidated asset -> 422
            build_blocked = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/avatar/build",
                json={"media_asset_ids": [valid_init["asset_id"]]},
                headers={"X-User-Id": str(user_id)},
            )
            assert build_blocked.status_code == 422
    finally:
        get_settings.cache_clear()
        await pool.close()
