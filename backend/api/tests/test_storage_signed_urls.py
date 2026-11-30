import os
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import boto3
import httpx
import pytest
from botocore.client import Config as BotoConfig

from app.core.migrations import apply_migrations
from app.core.storage import build_media_storage_key
from app.main import create_app

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


def test_build_media_storage_key_rejects_traversal() -> None:
    ws_id, ag_id, as_id = uuid4(), uuid4(), uuid4()
    key = build_media_storage_key(ws_id, ag_id, as_id, "avatar_01.png")
    assert key == f"workspaces/{ws_id}/agents/{ag_id}/media/{as_id}/avatar_01.png"

    for bad_name in ("../secret.png", "dir/file.png", ".hidden", "bad name.png"):
        with pytest.raises(ValueError):
            build_media_storage_key(ws_id, ag_id, as_id, bad_name)


@pytest.mark.asyncio
async def test_minio_presigned_put_get_and_private_access(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=2)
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
        pytest.skip(f"MinIO not reachable at {TEST_S3_ENDPOINT}: {exc}")

    monkeypatch.setenv("S3_ENDPOINT", TEST_S3_ENDPOINT)
    monkeypatch.setenv("S3_PUBLIC_ENDPOINT", TEST_S3_ENDPOINT)
    from app.core.config import get_settings

    get_settings.cache_clear()

    await apply_migrations(pool)
    app = create_app()
    app.state.clients = SimpleNamespace(db_pool=pool, redis=None, s3=s3)

    user_id = uuid4()
    slug = f"ws-s3-{uuid4().hex[:8]}"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'S3 Tester')",
                user_id,
                f"s3-{user_id.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as api_client:
            ws = (
                await api_client.post(
                    "/v1/workspaces",
                    json={"name": "S3 WS", "slug": slug},
                    headers={"X-User-Id": str(user_id), "X-Request-ID": "s3-corr-1"},
                )
            ).json()
            agent = (
                await api_client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "S3 Agent"},
                    headers={"X-User-Id": str(user_id), "X-Request-ID": "s3-corr-1"},
                )
            ).json()

            up_resp = await api_client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/media/presigned-upload",
                json={
                    "asset_type": "photo",
                    "filename": "hello.txt",
                    "mime_type": "text/plain",
                    "byte_size": 12,
                },
                headers={"X-User-Id": str(user_id), "X-Request-ID": "s3-corr-put"},
            )
            assert up_resp.status_code == 201
            up_data = up_resp.json()

            async with httpx.AsyncClient() as http:
                put_res = await http.put(
                    up_data["upload_url"],
                    content=b"hello-minio!",
                    headers={"Content-Type": "text/plain"},
                )
                assert put_res.status_code in (200, 204)

                # Unsigned direct GET must fail with 403 AccessDenied
                unsigned_res = await http.get(
                    f"{TEST_S3_ENDPOINT}/{TEST_S3_BUCKET}/{up_data['storage_key']}"
                )
                assert unsigned_res.status_code == 403

            dl_resp = await api_client.get(
                f"/v1/workspaces/{ws['id']}/media/{up_data['asset_id']}/presigned-download",
                headers={"X-User-Id": str(user_id), "X-Request-ID": "s3-corr-get"},
            )
            assert dl_resp.status_code == 200
            dl_url = dl_resp.json()["download_url"]

            async with httpx.AsyncClient() as http:
                get_res = await http.get(dl_url)
                assert get_res.status_code == 200
                assert get_res.content == b"hello-minio!"

            audit_resp = await api_client.get(
                f"/v1/workspaces/{ws['id']}/audit-logs",
                headers={"X-User-Id": str(user_id)},
            )
            assert audit_resp.status_code == 200
            actions = [(a["action"], a["correlation_id"]) for a in audit_resp.json()]
            assert ("media.presigned_put_issued", "s3-corr-put") in actions
            assert ("media.presigned_get_issued", "s3-corr-get") in actions
    finally:
        get_settings.cache_clear()
        await pool.close()
