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
async def test_media_upload_complete_and_provenance_endpoints(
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
    slug = f"ws-prov-{uuid4().hex[:8]}"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Prov Tester')",
                user_id,
                f"prov-{user_id.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Prov WS", "slug": slug},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "Prov Agent"},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={"consent_type": "memory_ingestion", "status": "granted"},
                headers={"X-User-Id": str(user_id)},
            )

            init_resp = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/media/uploads/init",
                json={
                    "asset_type": "video",
                    "filename": "clip.mp4",
                    "mime_type": "video/mp4",
                    "byte_size": 128,
                },
                headers={"X-User-Id": str(user_id)},
            )
            assert init_resp.status_code == 201
            init_data = init_resp.json()

            async with httpx.AsyncClient() as http:
                put_res = await http.put(
                    init_data["upload_url"],
                    content=b"fake-mp4-bytes",
                    headers={"Content-Type": "video/mp4"},
                )
                assert put_res.status_code in (200, 204)

            comp_resp = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/media/uploads/complete",
                json={"asset_id": init_data["asset_id"], "trigger_ingest": True},
                headers={"X-User-Id": str(user_id)},
            )
            assert comp_resp.status_code == 200
            comp_data = comp_resp.json()
            assert comp_data["status"] == "uploaded"
            assert comp_data["media_job"]["status"] == "queued"
            redis_mock.xadd.assert_awaited_once()

            job_resp = await client.get(
                f"/v1/workspaces/{ws['id']}/media/jobs/{comp_data['media_job']['id']}",
                headers={"X-User-Id": str(user_id)},
            )
            assert job_resp.status_code == 200
            assert job_resp.json()["media_asset_id"] == init_data["asset_id"]

            prov_resp = await client.get(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/media/{init_data['asset_id']}/provenance",
                headers={"X-User-Id": str(user_id)},
            )
            assert prov_resp.status_code == 200
            prov_data = prov_resp.json()
            assert prov_data["media_asset"]["id"] == init_data["asset_id"]
            assert prov_data["frames"] == []
            assert prov_data["transcript_segments"] == []
    finally:
        get_settings.cache_clear()
        await pool.close()
