import os
from uuid import uuid4

import asyncpg
import boto3
import pytest
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig

from worker.core.clients import WorkerClients
from worker.jobs.deletion import CascadeDeleteHandler
from worker.workflows.redis_queue import RedisJobContext

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6380/0")
TEST_S3_ENDPOINT = os.getenv("TEST_S3_ENDPOINT", "http://localhost:9000")
TEST_S3_BUCKET = os.getenv("TEST_S3_BUCKET", "personal-ai-world-dev")


async def _seed_tenant(
    pool: asyncpg.Pool,
    s3: object,
    redis_client: aioredis.Redis,
    label: str,
) -> dict[str, object]:
    user_id = uuid4()
    ws_id = uuid4()
    agent_id = uuid4()
    asset_id = uuid4()
    segment_id = uuid4()
    memory_id = uuid4()
    embedding_vec = "[" + ",".join(["0.01"] * 1536) + "]"

    async with pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, $3)",
                user_id,
                f"{label}-{user_id.hex[:8]}@example.com",
                label,
            )
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute("SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id))
            await conn.execute(
                "INSERT INTO workspaces (id, name, slug) VALUES ($1, $2, $3)",
                ws_id,
                f"WS {label}",
                f"ws-{label}-{ws_id.hex[:8]}",
            )
            await conn.execute(
                "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                ws_id,
                user_id,
            )
            await conn.execute(
                "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, $3, $4)",
                agent_id,
                ws_id,
                f"Agent {label}",
                user_id,
            )
            await conn.execute(
                """
                INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size)
                VALUES ($1, $2, $3, $4, 'photo', $5, 'image/png', 100)
                """,
                asset_id,
                ws_id,
                agent_id,
                user_id,
                f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/photo.png",
            )
            await conn.execute(
                """
                INSERT INTO transcript_segments (id, workspace_id, agent_id, media_asset_id, text)
                VALUES ($1, $2, $3, $4, 'hello world')
                """,
                segment_id,
                ws_id,
                agent_id,
                asset_id,
            )
            await conn.execute(
                "INSERT INTO memories (id, workspace_id, agent_id, content) VALUES ($1, $2, $3, 'memory')",
                memory_id,
                ws_id,
                agent_id,
            )
            await conn.execute(
                """
                INSERT INTO memory_embeddings (workspace_id, agent_id, memory_id, embedding)
                VALUES ($1, $2, $3, $4::vector)
                """,
                ws_id,
                agent_id,
                memory_id,
                embedding_vec,
            )

    for folder in ("media", "frames", "avatar", "voice"):
        s3.put_object(  # type: ignore[attr-defined]
            Bucket=TEST_S3_BUCKET,
            Key=f"workspaces/{ws_id}/agents/{agent_id}/{folder}/artifact.bin",
            Body=b"test-bytes",
        )
    await redis_client.set(f"paw:cache:{ws_id}:{agent_id}:manifest", "cached")

    return {"user_id": user_id, "ws_id": ws_id, "agent_id": agent_id}


@pytest.mark.asyncio
async def test_cascade_delete_handler_purges_target_and_is_idempotent() -> None:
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

    try:
        tenant_a = await _seed_tenant(pool, s3, redis_client, "alpha")
        tenant_b = await _seed_tenant(pool, s3, redis_client, "beta")

        deletion_job_id = uuid4()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_workspace_id', $1, true)",
                str(tenant_a["ws_id"]),
            )
            await conn.execute(
                """
                    INSERT INTO deletion_jobs (
                        id, workspace_id, agent_id, requested_by_user_id,
                        deletion_scope, target_resource_id, status, correlation_id
                    )
                    VALUES ($1, $2, $3, $4, 'agent_all', $3, 'queued', 'del-corr-1')
                    """,
                deletion_job_id,
                tenant_a["ws_id"],
                tenant_a["agent_id"],
                tenant_a["user_id"],
            )

        clients = WorkerClients(db_pool=pool, redis=redis_client, s3=s3)
        handler = CascadeDeleteHandler(clients=clients, s3_bucket=TEST_S3_BUCKET)
        ctx = RedisJobContext(
            job_id="stream-1",
            correlation_id="del-corr-1",
            attempt=1,
            redis=redis_client,
        )
        payload = {
            "deletion_job_id": str(deletion_job_id),
            "workspace_id": str(tenant_a["ws_id"]),
            "agent_id": str(tenant_a["agent_id"]),
            "deletion_scope": "agent_all",
            "target_resource_id": str(tenant_a["agent_id"]),
        }

        summary = await handler.handle(ctx, payload)
        assert summary["s3_objects_deleted"] == 4
        assert summary["redis_keys_deleted"] == 1
        assert summary["db_rows_deleted"]["agents"] == 1

        # Verify Agent A S3, Redis, and DB rows are gone, while audit_logs kept deletion.completed
        a_s3 = s3.list_objects_v2(
            Bucket=TEST_S3_BUCKET,
            Prefix=f"workspaces/{tenant_a['ws_id']}/agents/{tenant_a['agent_id']}/",
        )
        assert a_s3.get("KeyCount", 0) == 0
        assert await redis_client.get(f"paw:cache:{tenant_a['ws_id']}:{tenant_a['agent_id']}:manifest") is None

        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_workspace_id', $1, true)",
                str(tenant_a["ws_id"]),
            )
            assert await conn.fetchval("SELECT COUNT(*) FROM media_assets") == 0
            assert await conn.fetchval("SELECT COUNT(*) FROM memory_embeddings") == 0
            assert await conn.fetchval("SELECT COUNT(*) FROM agents") == 0
            assert (
                await conn.fetchval(
                    "SELECT COUNT(*) FROM audit_logs WHERE action = 'deletion.completed'"
                )
                == 1
            )

        # Verify Agent B in Workspace 2 is 100% untouched
        b_s3 = s3.list_objects_v2(
            Bucket=TEST_S3_BUCKET,
            Prefix=f"workspaces/{tenant_b['ws_id']}/agents/{tenant_b['agent_id']}/",
        )
        assert b_s3.get("KeyCount", 0) == 4
        assert await redis_client.get(f"paw:cache:{tenant_b['ws_id']}:{tenant_b['agent_id']}:manifest") == "cached"

        # Idempotency check: re-running same job succeeds cleanly with 0 deletions
        second_summary = await handler.handle(ctx, payload)
        assert second_summary["s3_objects_deleted"] == 0
    finally:
        await pool.close()
        await redis_client.aclose()
