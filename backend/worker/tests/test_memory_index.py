import os
from uuid import uuid4

import asyncpg
import pytest
import redis.asyncio as aioredis

from worker.core.clients import WorkerClients
from worker.jobs.memory import MemoryExtractAndIndexHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")


@pytest.mark.asyncio
async def test_memory_extract_and_index_is_idempotent() -> None:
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

    user_id, ws_id, agent_id, asset_id = uuid4(), uuid4(), uuid4(), uuid4()

    try:
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Mem Indexer')",
                    user_id,
                    f"mem-{user_id.hex[:8]}@example.com",
                )
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'Mem WS', $2)",
                    ws_id,
                    f"ws-mem-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'Mem Agent', $3)",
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
                    VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 1024, 'validated')
                    """,
                    asset_id,
                    ws_id,
                    agent_id,
                    user_id,
                    f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/clip.wav",
                )
                await conn.execute(
                    """
                    INSERT INTO transcript_segments (workspace_id, agent_id, media_asset_id, start_ms, end_ms, text)
                    VALUES
                        ($1, $2, $3, 0, 1500, 'I love drinking filter coffee every morning.'),
                        ($1, $2, $3, 1600, 3200, 'Last summer we went on a trip to Goa.')
                    """,
                    ws_id,
                    agent_id,
                    asset_id,
                )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=None)
        handler = MemoryExtractAndIndexHandler(clients=clients)
        ctx = RedisJobContext(
            job_id="stream-mem-1", correlation_id="mem-corr-1", attempt=1, redis=redis_client
        )
        payload = {
            "workspace_id": str(ws_id),
            "agent_id": str(agent_id),
            "media_asset_id": str(asset_id),
        }

        res1 = await handler.handle(ctx, payload)
        res2 = await handler.handle(ctx, payload)
        assert res1["indexed_count"] == 2
        assert res2["indexed_count"] == 2

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                mem_rows = await conn.fetch(
                    "SELECT memory_type, verification_status FROM memories WHERE agent_id = $1 ORDER BY created_at ASC",
                    agent_id,
                )
                assert len(mem_rows) == 2
                assert {r["memory_type"] for r in mem_rows} == {"semantic", "episodic"}
                assert all(r["verification_status"] == "candidate" for r in mem_rows)
                assert (
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM memory_sources WHERE media_asset_id = $1", asset_id
                    )
                    == 2
                )
                assert (
                    await conn.fetchval(
                        "SELECT COUNT(*) FROM memory_embeddings WHERE agent_id = $1", agent_id
                    )
                    == 2
                )
    finally:
        await pool.close()
        await redis_client.aclose()
