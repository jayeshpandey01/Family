import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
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


@pytest.mark.asyncio
async def test_granular_consent_enforcement_revocation_and_expiry() -> None:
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
    app.state.clients = SimpleNamespace(db_pool=pool, redis=redis_mock, s3=MagicMock())

    user_id = uuid4()
    slug = f"ws-consent-{uuid4().hex[:8]}"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Consent Tester')",
                user_id,
                f"consent-{user_id.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Consent WS", "slug": slug},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "Consent Agent"},
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()

            # Grant ONLY visual_likeness
            grant_resp = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={"consent_type": "visual_likeness", "status": "granted"},
                headers={"X-User-Id": str(user_id)},
            )
            assert grant_resp.status_code == 201

            # Avatar endpoints pass; voice & memory remain 403 (no bleed-over)
            assert (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/avatar/build",
                    headers={"X-User-Id": str(user_id)},
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/voice/profiles",
                    headers={"X-User-Id": str(user_id)},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/memories/index",
                    headers={"X-User-Id": str(user_id)},
                )
            ).status_code == 403

            # Revoke visual_likeness -> immediately blocks avatar/build + enqueues deletion job
            revoke_resp = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={
                    "consent_type": "visual_likeness",
                    "status": "revoked",
                    "revocation_reason": "user_requested",
                },
                headers={"X-User-Id": str(user_id)},
            )
            assert revoke_resp.status_code == 201
            revoked_data = revoke_resp.json()
            assert revoked_data["revoked_at"] is not None
            assert revoked_data["revocation_reason"] == "user_requested"
            redis_mock.xadd.assert_awaited()

            assert (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/avatar/build",
                    headers={"X-User-Id": str(user_id)},
                )
            ).status_code == 403

            # Expired scope.expires_at -> treated as unauthorized (403)
            past = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
            await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={
                    "consent_type": "voice_cloning",
                    "status": "granted",
                    "scope": {"expires_at": past},
                },
                headers={"X-User-Id": str(user_id)},
            )
            assert (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/voice/generate",
                    headers={"X-User-Id": str(user_id)},
                )
            ).status_code == 403

            # Verify summary + audit logs
            summary = (
                await client.get(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents/summary",
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            summary_map = {item["consent_type"]: item["active"] for item in summary}
            assert summary_map["visual_likeness"] is False
            assert summary_map["voice_cloning"] is False

            audits = (
                await client.get(
                    f"/v1/workspaces/{ws['id']}/audit-logs",
                    headers={"X-User-Id": str(user_id)},
                )
            ).json()
            actions = {a["action"] for a in audits}
            assert "consent.granted" in actions
            assert "consent.revoked" in actions
            assert "consent.check_denied" in actions
            assert "deletion.requested" in actions
    finally:
        await pool.close()
