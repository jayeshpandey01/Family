import json
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from app.core.migrations import apply_migrations
from app.main import create_app

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


@pytest.mark.asyncio
async def test_avatar_build_enqueues_vrm_and_manifest_returns_presigned_url() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    await apply_migrations(pool)
    app = create_app()
    redis_mock = AsyncMock()
    redis_mock.get = AsyncMock(return_value=None)
    redis_mock.xadd = AsyncMock(return_value="1-0")
    redis_mock.hset = AsyncMock(return_value=1)
    redis_mock.set = AsyncMock(return_value=True)

    s3_mock = MagicMock()
    s3_mock.generate_presigned_url = MagicMock(
        return_value="http://localhost:9000/personal-ai-world-dev/avatar.vrm?sig=test"
    )
    app.state.clients = SimpleNamespace(db_pool=pool, redis=redis_mock, s3=s3_mock)

    user_id = uuid4()
    ws_id: str | None = None

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'AvatarUser')",
                user_id,
                f"av-{user_id.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Avatar WS", "slug": f"avws-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            ws_id = ws["id"]

            agent = (
                await client.post(
                    f"/v1/workspaces/{ws_id}/agents",
                    json={"display_name": "Avatar Agent"},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            agent_id = agent["id"]

            # Grant visual_likeness consent
            grant = await client.post(
                f"/v1/workspaces/{ws_id}/agents/{agent_id}/consents",
                json={"consent_type": "visual_likeness", "status": "granted"},
                headers={"X-User-Id": str(user_id)},
            )
            assert grant.status_code == 201

            # Manifest before build -> not_built
            manifest_before = await client.get(
                f"/v1/workspaces/{ws_id}/agents/{agent_id}/avatar/manifest",
                headers={"X-User-Id": str(user_id)},
            )
            assert manifest_before.status_code == 200
            assert manifest_before.json()["status"] == "not_built"
            assert manifest_before.json()["avatar_url"] is None

            # Insert a validated media_asset directly
            asset_id = uuid4()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_id
                    )
                    await conn.execute(
                        """
                        INSERT INTO media_assets (
                            id, workspace_id, agent_id, uploaded_by_user_id,
                            asset_type, storage_key, mime_type, byte_size, status, quality_metadata
                        )
                        VALUES ($1, $2, $3, $4, 'photo', $5, 'image/png', 2048, 'validated', $6::jsonb)
                        """,
                        asset_id,
                        UUID(ws_id),
                        UUID(agent_id),
                        user_id,
                        f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/portrait.png",
                        json.dumps({"quality_gate": {"passed": True}}),
                    )

            # Trigger avatar/build -> enqueues avatar.reconstruct (mode=vrm_3d)
            build_resp = await client.post(
                f"/v1/workspaces/{ws_id}/agents/{agent_id}/avatar/build",
                json={"media_asset_ids": [str(asset_id)], "mode": "vrm_3d"},
                headers={"X-User-Id": str(user_id)},
            )
            assert build_resp.status_code == 200
            build_data = build_resp.json()
            assert build_data["status"] == "accepted"
            assert build_data["mode"] == "vrm_3d"
            assert build_data["job_id"] is not None
            av_version_id = build_data["avatar_version_id"]
            redis_mock.xadd.assert_awaited()

            # Simulate worker completing avatar_versions row
            storage_key = f"workspaces/{ws_id}/agents/{agent_id}/avatar/vrm/{av_version_id}/avatar.vrm"
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_id
                    )
                    await conn.execute(
                        """
                        INSERT INTO avatar_versions (id, workspace_id, agent_id, storage_key, format, status)
                        VALUES ($1, $2, $3, $4, 'vrm', 'ready')
                        """,
                        UUID(av_version_id),
                        UUID(ws_id),
                        UUID(agent_id),
                        storage_key,
                    )

            # Manifest after build -> ready with presigned URL
            manifest_after = await client.get(
                f"/v1/workspaces/{ws_id}/agents/{agent_id}/avatar/manifest",
                headers={"X-User-Id": str(user_id)},
            )
            assert manifest_after.status_code == 200
            mdata = manifest_after.json()
            assert mdata["status"] == "ready"
            assert mdata["format"] == "vrm"
            assert mdata["avatar_version_id"] == av_version_id
            assert mdata["avatar_url"].startswith("http://localhost:9000/")
    finally:
        async with pool.acquire() as conn:
            if ws_id is not None:
                await conn.execute("DELETE FROM workspaces WHERE id = $1", UUID(ws_id))
            await conn.execute("DELETE FROM users WHERE id = $1", user_id)
        await pool.close()
