import asyncio
import json
from typing import Any
from uuid import UUID

from worker.core.clients import WorkerClients
from worker.core.logging import get_logger
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)


def _s3_prefixes_for_scope(
    workspace_id: str,
    agent_id: str | None,
    scope: str,
    target_resource_id: str,
) -> list[str]:
    if not agent_id:
        return []
    base = f"workspaces/{workspace_id}/agents/{agent_id}"
    if scope == "agent_all":
        return [f"{base}/"]
    if scope == "visual_likeness":
        return [f"{base}/avatar/", f"{base}/frames/"]
    if scope == "voice_cloning":
        return [f"{base}/voice/"]
    if scope == "memory_ingestion":
        return [f"{base}/media/", f"{base}/frames/", f"{base}/transcripts/"]
    if scope == "media_asset":
        return [
            f"{base}/media/{target_resource_id}/",
            f"{base}/frames/{target_resource_id}/",
            f"{base}/transcripts/{target_resource_id}/",
        ]
    return []


def _purge_s3_prefixes_sync(s3_client: Any, bucket: str, prefixes: list[str]) -> int:
    deleted_count = 0
    for prefix in prefixes:
        paginator = s3_client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
            contents = page.get("Contents", [])
            if not contents:
                continue
            objects = [{"Key": obj["Key"]} for obj in contents]
            s3_client.delete_objects(Bucket=bucket, Delete={"Objects": objects, "Quiet": True})
            deleted_count += len(objects)
    return deleted_count


def _parse_deleted_count(status_tag: str) -> int:
    # asyncpg returns e.g. "DELETE 3"
    parts = status_tag.split()
    if parts and parts[-1].isdigit():
        return int(parts[-1])
    return 0


class CascadeDeleteHandler:
    """Idempotent cascade hard-delete handler for S3, PostgreSQL (RLS), and Redis."""

    job_type = "privacy.cascade_delete"

    def __init__(self, clients: WorkerClients, s3_bucket: str) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        deletion_job_id = UUID(payload["deletion_job_id"])
        workspace_id = UUID(payload["workspace_id"])
        agent_id_raw: str | None = payload.get("agent_id")
        agent_id = UUID(agent_id_raw) if agent_id_raw else None
        scope: str = payload["deletion_scope"]
        target_resource_id = UUID(payload["target_resource_id"])

        async with self._clients.db_pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_workspace_id', $1, true)",
                str(workspace_id),
            )
            await conn.execute(
                """
                    UPDATE deletion_jobs
                    SET status = 'running', started_at = COALESCE(started_at, NOW())
                    WHERE workspace_id = $1 AND id = $2
                    """,
                workspace_id,
                deletion_job_id,
            )

        await ctx.heartbeat({"stage": "purging_s3"})
        prefixes = _s3_prefixes_for_scope(
            str(workspace_id),
            str(agent_id) if agent_id else None,
            scope,
            str(target_resource_id),
        )
        s3_deleted = await asyncio.to_thread(
            _purge_s3_prefixes_sync,
            self._clients.s3,
            self._s3_bucket,
            prefixes,
        )

        await ctx.heartbeat({"stage": "purging_postgres"})
        db_deleted: dict[str, int] = {}
        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )

                if scope == "media_asset":
                    for tbl, col in (
                        ("memory_sources", "media_asset_id"),
                        ("transcript_segments", "media_asset_id"),
                        ("media_frames", "media_asset_id"),
                        ("media_jobs", "media_asset_id"),
                        ("media_assets", "id"),
                    ):
                        db_deleted[tbl] = _parse_deleted_count(
                            await conn.execute(
                                f"DELETE FROM {tbl} WHERE workspace_id = $1 AND {col} = $2",
                                workspace_id,
                                target_resource_id,
                            )
                        )
                elif agent_id is not None:
                    if scope in {"agent_all", "memory_ingestion"}:
                        for tbl in (
                            "memory_embeddings",
                            "memory_sources",
                            "memories",
                            "transcript_segments",
                            "media_frames",
                            "media_jobs",
                            "media_assets",
                        ):
                            db_deleted[tbl] = _parse_deleted_count(
                                await conn.execute(
                                    f"DELETE FROM {tbl} WHERE workspace_id = $1 AND agent_id = $2",
                                    workspace_id,
                                    agent_id,
                                )
                            )
                    if scope in {"agent_all", "voice_cloning"}:
                        for tbl in ("voice_stream_metrics", "voice_jobs", "voice_profiles"):
                            db_deleted[tbl] = _parse_deleted_count(
                                await conn.execute(
                                    f"DELETE FROM {tbl} WHERE workspace_id = $1 AND agent_id = $2",
                                    workspace_id,
                                    agent_id,
                                )
                            )
                    if scope in {"agent_all", "visual_likeness"}:
                        db_deleted["avatar_versions"] = _parse_deleted_count(
                            await conn.execute(
                                "DELETE FROM avatar_versions WHERE workspace_id = $1 AND agent_id = $2",
                                workspace_id,
                                agent_id,
                            )
                        )
                    if scope == "agent_all":
                        for tbl in ("action_events", "messages", "conversations"):
                            db_deleted[tbl] = _parse_deleted_count(
                                await conn.execute(
                                    f"DELETE FROM {tbl} WHERE workspace_id = $1 AND agent_id = $2",
                                    workspace_id,
                                    agent_id,
                                )
                            )
                        db_deleted["agents"] = _parse_deleted_count(
                            await conn.execute(
                                "DELETE FROM agents WHERE workspace_id = $1 AND id = $2",
                                workspace_id,
                                agent_id,
                            )
                        )

                await ctx.heartbeat({"stage": "purging_redis"})
                redis_deleted = 0
                if agent_id is not None:
                    pattern = f"paw:cache:{workspace_id}:{agent_id}:*"
                    keys = [k async for k in self._clients.redis.scan_iter(match=pattern)]
                    if keys:
                        redis_deleted = int(await self._clients.redis.delete(*keys))

                summary = {
                    "s3_objects_deleted": s3_deleted,
                    "db_rows_deleted": db_deleted,
                    "redis_keys_deleted": redis_deleted,
                }
                await conn.execute(
                    """
                    UPDATE deletion_jobs
                    SET status = 'completed', summary = $3::jsonb, completed_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    deletion_job_id,
                    json.dumps(summary),
                )
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, 'deletion.completed', 'deletion_job', $2, $3, $4::jsonb)
                    """,
                    workspace_id,
                    str(deletion_job_id),
                    ctx.correlation_id,
                    json.dumps(summary),
                )

        logger.info(
            "cascade_delete_completed",
            deletion_job_id=str(deletion_job_id),
            scope=scope,
            s3_deleted=s3_deleted,
            db_deleted=db_deleted,
        )
        return summary
