import os
from types import SimpleNamespace
from unittest.mock import MagicMock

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
async def test_dev_user_upsert_is_idempotent() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=2)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    await apply_migrations(pool)
    app = create_app()
    app.state.clients = SimpleNamespace(db_pool=pool, redis=MagicMock(), s3=MagicMock())

    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post(
                "/v1/identity/dev-user",
                json={"email": "studio-dev@example.com", "display_name": "Studio Dev"},
            )
            assert r1.status_code == 200
            r2 = await client.post(
                "/v1/identity/dev-user",
                json={"email": "studio-dev@example.com", "display_name": "Studio Dev 2"},
            )
            assert r2.status_code == 200
            assert r1.json()["id"] == r2.json()["id"]
            assert r2.json()["display_name"] == "Studio Dev 2"
    finally:
        await pool.close()
