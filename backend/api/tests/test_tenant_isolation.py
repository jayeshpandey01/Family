import os
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import asyncpg
import httpx
import pytest

from app.core.migrations import apply_migrations
from app.main import create_app

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


async def _get_pool_or_skip() -> asyncpg.Pool:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable at {TEST_DATABASE_URL}: {exc}")
    await apply_migrations(pool)
    return pool


@pytest.mark.asyncio
async def test_cross_tenant_isolation_http_and_rls() -> None:
    pool = await _get_pool_or_skip()
    app = create_app()
    s3_mock = MagicMock()
    s3_mock.generate_presigned_url = MagicMock(return_value="http://minio:9000/signed")
    app.state.clients = SimpleNamespace(db_pool=pool, redis=MagicMock(), s3=s3_mock)

    user_a = uuid4()
    user_b = uuid4()
    slug_a = f"ws-a-{uuid4().hex[:8]}"
    slug_b = f"ws-b-{uuid4().hex[:8]}"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'User A'), ($3, $4, 'User B')",
                user_a,
                f"a-{user_a.hex[:8]}@example.com",
                user_b,
                f"b-{user_b.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws_a = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Workspace A", "slug": slug_a},
                    headers={"X-User-Id": str(user_a)},
                )
            ).json()
            ws_b = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Workspace B", "slug": slug_b},
                    headers={"X-User-Id": str(user_b)},
                )
            ).json()

            agent_a = (
                await client.post(
                    f"/v1/workspaces/{ws_a['id']}/agents",
                    json={"display_name": "Agent Alpha"},
                    headers={"X-User-Id": str(user_a)},
                )
            ).json()

            consent_resp = await client.post(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/consents",
                json={"consent_type": "visual_likeness", "status": "granted"},
                headers={"X-User-Id": str(user_a)},
            )
            assert consent_resp.status_code == 201

            media_resp = await client.post(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/media/presigned-upload",
                json={
                    "asset_type": "photo",
                    "filename": "portrait.png",
                    "mime_type": "image/png",
                    "byte_size": 1024,
                },
                headers={"X-User-Id": str(user_a)},
            )
            assert media_resp.status_code == 201
            asset_a = media_resp.json()

            # Cross-tenant User B attempts against Workspace A -> 403 Forbidden
            assert (
                await client.get(
                    f"/v1/workspaces/{ws_a['id']}/agents",
                    headers={"X-User-Id": str(user_b)},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/consents",
                    json={"consent_type": "visual_likeness", "status": "revoked"},
                    headers={"X-User-Id": str(user_b)},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/v1/workspaces/{ws_a['id']}/media/{asset_a['asset_id']}/presigned-download",
                    headers={"X-User-Id": str(user_b)},
                )
            ).status_code == 403

            # User B attempting to access Workspace A's agent/media via Workspace B -> 404 Not Found
            assert (
                await client.get(
                    f"/v1/workspaces/{ws_b['id']}/agents/{agent_a['id']}/consents",
                    headers={"X-User-Id": str(user_b)},
                )
            ).status_code == 404
            assert (
                await client.get(
                    f"/v1/workspaces/{ws_b['id']}/media/{asset_a['asset_id']}/presigned-download",
                    headers={"X-User-Id": str(user_b)},
                )
            ).status_code == 404

        # Direct SQL RLS check as non-superuser paw_app
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    ws_b["id"],
                )
                leaked_agents = await conn.fetch(
                    "SELECT id FROM agents WHERE id = $1",
                    agent_a["id"],
                )
                assert leaked_agents == []

            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute("SELECT set_config('app.current_workspace_id', '', true)")
                assert await conn.fetch("SELECT id FROM agents WHERE id = $1", agent_a["id"]) == []
    finally:
        await pool.close()
