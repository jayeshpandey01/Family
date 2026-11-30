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
async def test_voice_api_consent_gating_revocation_and_tenant_isolation() -> None:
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
    s3_mock.generate_presigned_url = MagicMock(return_value="http://localhost:9000/signed-wav")
    app.state.clients = SimpleNamespace(db_pool=pool, redis=redis_mock, s3=s3_mock)

    user_a = uuid4()
    user_b = uuid4()

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'VA'), ($3, $4, 'VB')",
                user_a,
                f"va-{user_a.hex[:8]}@example.com",
                user_b,
                f"vb-{user_b.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws_a = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Voice WS A", "slug": f"vws-a-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(user_a)},
                )
            ).json()
            ws_b = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Voice WS B", "slug": f"vws-b-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(user_b)},
                )
            ).json()
            agent_a = (
                await client.post(
                    f"/v1/workspaces/{ws_a['id']}/agents",
                    json={"display_name": "Voice Agent"},
                    headers={"X-User-Id": str(user_a)},
                )
            ).json()

            asset_id = uuid4()
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_a["id"]
                    )
                    await conn.execute(
                        """
                        INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                        VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 1024, 'validated')
                        """,
                        asset_id,
                        UUID(ws_a["id"]),
                        UUID(agent_a["id"]),
                        user_a,
                        f"workspaces/{ws_a['id']}/agents/{agent_a['id']}/media/{asset_id}/ref.wav",
                    )

            headers_a = {"X-User-Id": str(user_a), "X-Workspace-Id": ws_a["id"]}
            headers_b = {"X-User-Id": str(user_b), "X-Workspace-Id": ws_b["id"]}

            # 1. Without voice_cloning consent -> 403
            denied = await client.post(
                "/v1/voice/profiles",
                json={
                    "agent_id": agent_a["id"],
                    "display_name": "Hindi Voice",
                    "reference_media_asset_id": str(asset_id),
                    "reference_text": "नमस्ते",
                    "language": "hi",
                },
                headers=headers_a,
            )
            assert denied.status_code == 403

            # 2. Grant voice_cloning -> profile creation succeeds (201)
            await client.post(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/consents",
                json={"consent_type": "voice_cloning", "status": "granted"},
                headers={"X-User-Id": str(user_a)},
            )
            prof_resp = await client.post(
                "/v1/voice/profiles",
                json={
                    "agent_id": agent_a["id"],
                    "display_name": "Hindi Voice",
                    "reference_media_asset_id": str(asset_id),
                    "reference_text": "नमस्ते",
                    "language": "hi",
                },
                headers=headers_a,
            )
            assert prof_resp.status_code == 201
            profile_id = prof_resp.json()["profile"]["id"]
            assert prof_resp.json()["profile"]["provider"] == "indicf5"

            # Mark profile ready & simulate completed job to test presigned download + revocation
            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_a["id"]
                    )
                    await conn.execute(
                        "UPDATE voice_profiles SET status = 'ready' WHERE id = $1",
                        UUID(profile_id),
                    )

            gen_resp = await client.post(
                "/v1/voice/generate",
                json={
                    "agent_id": agent_a["id"],
                    "voice_profile_id": profile_id,
                    "text": "नमस्ते दुनिया",
                    "language": "hi",
                },
                headers=headers_a,
            )
            assert gen_resp.status_code == 202
            synth_job_id = gen_resp.json()["id"]

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_a["id"]
                    )
                    await conn.execute(
                        """
                        UPDATE voice_jobs
                        SET status = 'completed',
                            output_storage_key = $2
                        WHERE id = $1
                        """,
                        UUID(synth_job_id),
                        f"workspaces/{ws_a['id']}/agents/{agent_a['id']}/voice/outputs/{synth_job_id}.wav",
                    )

            # Completed job returns presigned download_url while consent is active
            job_ok = await client.get(f"/v1/voice/jobs/{synth_job_id}", headers=headers_a)
            assert job_ok.status_code == 200
            assert job_ok.json()["download_url"] == "http://localhost:9000/signed-wav"

            # Cross-tenant isolation: Workspace B cannot read profile or job
            assert (
                await client.get(f"/v1/voice/jobs/{synth_job_id}", headers=headers_b)
            ).status_code == 404
            assert (
                await client.get("/v1/voice/profiles", headers=headers_b)
            ).json() == []

            # Revoke voice_cloning -> blocks presigned audio download (403) and triggers cascade deletion
            await client.post(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/consents",
                json={"consent_type": "voice_cloning", "status": "revoked"},
                headers={"X-User-Id": str(user_a)},
            )
            job_blocked = await client.get(f"/v1/voice/jobs/{synth_job_id}", headers=headers_a)
            assert job_blocked.status_code == 403
    finally:
        await pool.close()
