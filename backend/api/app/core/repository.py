import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg

from app.core.db import TenantContext


class AuditLogRepository:
    """Append-only audit log repository."""

    async def append(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        action: str,
        resource_type: str,
        resource_id: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO audit_logs (
                workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
            RETURNING id, workspace_id, actor_user_id, action, resource_type, resource_id,
                      correlation_id, metadata, created_at
            """,
            ctx.workspace_id,
            ctx.user_id,
            action,
            resource_type,
            resource_id,
            ctx.correlation_id,
            json.dumps(metadata or {}),
        )
        return dict(row)

    async def list_recent(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, actor_user_id, action, resource_type, resource_id,
                   correlation_id, metadata, created_at
            FROM audit_logs
            WHERE workspace_id = $1
            ORDER BY created_at DESC
            LIMIT $2
            """,
            ctx.workspace_id,
            limit,
        )
        return [dict(r) for r in rows]





class WorkspaceRepository:
    """Repository for workspaces and memberships."""

    async def create_workspace(
        self,
        pool: asyncpg.Pool,
        user_id: UUID,
        name: str,
        slug: str,
        correlation_id: str,
    ) -> dict[str, Any]:
        workspace_id = uuid4()
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_workspace_id', $1, true)",
                str(workspace_id),
            )
            ws = await conn.fetchrow(
                """
                    INSERT INTO workspaces (id, name, slug, status)
                    VALUES ($1, $2, $3, 'active')
                    RETURNING id, name, slug, status, created_at, updated_at
                    """,
                workspace_id,
                name,
                slug,
            )
            await conn.execute(
                """
                    INSERT INTO memberships (workspace_id, user_id, role)
                    VALUES ($1, $2, 'owner')
                    """,
                workspace_id,
                user_id,
            )
            ctx = TenantContext(
                workspace_id=workspace_id,
                user_id=user_id,
                role="owner",
                correlation_id=correlation_id,
            )
            await AuditLogRepository().append(
                conn,
                ctx,
                action="workspace.created",
                resource_type="workspace",
                resource_id=str(workspace_id),
                metadata={"slug": slug},
            )
            return dict(ws)

    async def list_for_user(self, pool: asyncpg.Pool, user_id: UUID) -> list[dict[str, Any]]:
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("SET LOCAL ROLE paw_app")
            await conn.execute(
                "SELECT set_config('app.current_user_id', $1, true)",
                str(user_id),
            )
            rows = await conn.fetch(
                """
                    SELECT w.id, w.name, w.slug, w.status, m.role, w.created_at, w.updated_at
                    FROM workspaces w
                    JOIN memberships m ON m.workspace_id = w.id
                    WHERE m.user_id = $1 AND w.status != 'deleted'
                    ORDER BY w.created_at DESC
                    """,
                user_id,
            )
            return [dict(r) for r in rows]





class AgentRepository:
    """Workspace-scoped repository for agents."""

    async def create(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        display_name: str,
        persona_summary: str = "",
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO agents (workspace_id, display_name, persona_summary, created_by)
            VALUES ($1, $2, $3, $4)
            RETURNING id, workspace_id, display_name, persona_summary, status, created_by, created_at, updated_at
            """,
            ctx.workspace_id,
            display_name,
            persona_summary,
            ctx.user_id,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="agent.created",
            resource_type="agent",
            resource_id=str(row["id"]),
            metadata={"display_name": display_name},
        )
        return dict(row)

    async def list_in_workspace(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, display_name, persona_summary, status, created_by, created_at, updated_at
            FROM agents
            WHERE workspace_id = $1 AND status != 'deleted'
            ORDER BY created_at DESC
            """,
            ctx.workspace_id,
        )
        return [dict(r) for r in rows]




    async def get_by_id(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, display_name, persona_summary, status, created_by, created_at, updated_at
            FROM agents
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            agent_id,
        )
        return dict(row) if row else None




class ConsentRepository:
    """Workspace-scoped repository for agent_consents."""

    async def record_consent(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        consent_type: str,
        status_value: str,
        scope: dict[str, Any] | None = None,
        revocation_reason: str | None = None,
    ) -> dict[str, Any]:
        revoked_at = datetime.now(UTC) if status_value == "revoked" else None
        row = await conn.fetchrow(
            """
            INSERT INTO agent_consents (
                workspace_id, agent_id, granted_by_user_id, consent_type, scope, status, revoked_at, revocation_reason
            )
            VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7, $8)
            RETURNING id, workspace_id, agent_id, granted_by_user_id, consent_type, scope,
                      status, granted_at, revoked_at, revocation_reason
            """,
            ctx.workspace_id,
            agent_id,
            ctx.user_id,
            consent_type,
            json.dumps(scope or {}),
            status_value,
            revoked_at,
            revocation_reason,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action=f"consent.{status_value}",
            resource_type="agent_consent",
            resource_id=str(row["id"]),
            metadata={"agent_id": str(agent_id), "consent_type": consent_type},
        )
        return dict(row)

    async def list_for_agent(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, granted_by_user_id, consent_type, scope,
                   status, granted_at, revoked_at, revocation_reason
            FROM agent_consents
            WHERE workspace_id = $1 AND agent_id = $2
            ORDER BY granted_at DESC, id DESC
            """,
            ctx.workspace_id,
            agent_id,
        )
        return [dict(r) for r in rows]




    async def get_latest(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        consent_type: str,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, granted_by_user_id, consent_type, scope,
                   status, granted_at, revoked_at, revocation_reason
            FROM agent_consents
            WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = $3
            ORDER BY granted_at DESC, id DESC
            LIMIT 1
            """,
            ctx.workspace_id,
            agent_id,
            consent_type,
        )
        return dict(row) if row else None




class DeletionJobRepository:
    """Workspace-scoped repository for deletion_jobs."""

    async def create_job(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID | None,
        deletion_scope: str,
        target_resource_id: UUID,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO deletion_jobs (
                workspace_id, agent_id, requested_by_user_id, deletion_scope,
                target_resource_id, status, correlation_id
            )
            VALUES ($1, $2, $3, $4, $5, 'queued', $6)
            RETURNING id, workspace_id, agent_id, requested_by_user_id, deletion_scope,
                      target_resource_id, status, summary, error_message, correlation_id,
                      created_at, started_at, completed_at
            """,
            ctx.workspace_id,
            agent_id,
            ctx.user_id,
            deletion_scope,
            target_resource_id,
            ctx.correlation_id,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="deletion.requested",
            resource_type="deletion_job",
            resource_id=str(row["id"]),
            metadata={
                "deletion_scope": deletion_scope,
                "target_resource_id": str(target_resource_id),
            },
        )
        return dict(row)

    async def get_by_id(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        job_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, requested_by_user_id, deletion_scope,
                   target_resource_id, status, summary, error_message, correlation_id,
                   created_at, started_at, completed_at
            FROM deletion_jobs
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            job_id,
        )
        return dict(row) if row else None




class MediaAssetRepository:
    """Workspace-scoped repository for media_assets."""

    async def create_pending(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_id: UUID,
        agent_id: UUID,
        asset_type: str,
        storage_key: str,
        mime_type: str,
        byte_size: int,
        sha256_checksum: str | None = None,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO media_assets (
                id, workspace_id, agent_id, uploaded_by_user_id, asset_type,
                storage_key, mime_type, byte_size, sha256_checksum, status
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'pending_upload')
            RETURNING id, workspace_id, agent_id, uploaded_by_user_id, asset_type,
                      storage_key, mime_type, byte_size, sha256_checksum, status,
                      quality_metadata, created_at, updated_at, deleted_at
            """,
            asset_id,
            ctx.workspace_id,
            agent_id,
            ctx.user_id,
            asset_type,
            storage_key,
            mime_type,
            byte_size,
            sha256_checksum,
        )
        return dict(row)

    async def get_by_id(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, uploaded_by_user_id, asset_type,
                   storage_key, mime_type, byte_size, sha256_checksum, status,
                   quality_metadata, created_at, updated_at, deleted_at
            FROM media_assets
            WHERE workspace_id = $1 AND id = $2 AND deleted_at IS NULL
            """,
            ctx.workspace_id,
            asset_id,
        )
        return dict(row) if row else None



    async def get_many_by_ids(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_ids: list[UUID],
    ) -> list[dict[str, Any]]:
        if not asset_ids:
            return []
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, status, quality_metadata
            FROM media_assets
            WHERE workspace_id = $1 AND id = ANY($2::uuid[]) AND deleted_at IS NULL
            """,
            ctx.workspace_id,
            asset_ids,
        )
        return [dict(r) for r in rows]




    async def mark_uploaded(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_id: UUID,
        sha256_checksum: str | None = None,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            UPDATE media_assets
            SET status = 'uploaded',
                sha256_checksum = COALESCE($3, sha256_checksum),
                updated_at = NOW()
            WHERE workspace_id = $1 AND id = $2 AND deleted_at IS NULL
            RETURNING id, workspace_id, agent_id, uploaded_by_user_id, asset_type,
                      storage_key, mime_type, byte_size, sha256_checksum, status,
                      quality_metadata, created_at, updated_at, deleted_at
            """,
            ctx.workspace_id,
            asset_id,
            sha256_checksum,
        )
        return dict(row) if row else None




class MediaJobRepository:
    """Workspace-scoped repository for media_jobs."""

    async def create_job(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        media_asset_id: UUID,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO media_jobs (
                workspace_id, agent_id, media_asset_id, job_type, status, correlation_id
            )
            VALUES ($1, $2, $3, 'media.ingest', 'queued', $4)
            RETURNING id, workspace_id, agent_id, media_asset_id, job_type, status,
                      extracted_audio_key, frame_count, segment_count, duration_ms,
                      error_message, correlation_id, created_at, started_at, completed_at
            """,
            ctx.workspace_id,
            agent_id,
            media_asset_id,
            ctx.correlation_id,
        )
        return dict(row)

    async def get_by_id(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        job_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, media_asset_id, job_type, status,
                   extracted_audio_key, frame_count, segment_count, duration_ms,
                   error_message, correlation_id, created_at, started_at, completed_at
            FROM media_jobs
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            job_id,
        )
        return dict(row) if row else None

    async def list_jobs(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID | None = None,
        status_filter: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        conditions = ["workspace_id = $1"]
        params: list[Any] = [ctx.workspace_id]
        if agent_id is not None:
            params.append(agent_id)
            conditions.append(f"agent_id = ${len(params)}")
        if status_filter is not None:
            params.append(status_filter)
            conditions.append(f"status = ${len(params)}")
        params.append(min(max(limit, 1), 200))
        where_clause = " AND ".join(conditions)
        rows = await conn.fetch(
            f"""
            SELECT id, workspace_id, agent_id, media_asset_id, job_type, status,
                   extracted_audio_key, frame_count, segment_count, duration_ms,
                   error_message, correlation_id, created_at, started_at, completed_at
            FROM media_jobs
            WHERE {where_clause}
            ORDER BY created_at DESC
            LIMIT ${len(params)}
            """,
            *params,
        )
        return [dict(r) for r in rows]







class MediaProvenanceRepository:
    """Workspace-scoped repository for media_frames and transcript_segments."""

    async def list_frames_for_asset(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_id: UUID,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, media_asset_id, frame_index,
                   timestamp_ms, storage_key, width, height, sharpness_score, created_at
            FROM media_frames
            WHERE workspace_id = $1 AND media_asset_id = $2
            ORDER BY timestamp_ms ASC, frame_index ASC
            """,
            ctx.workspace_id,
            asset_id,
        )
        return [dict(r) for r in rows]




    async def list_transcript_segments_for_asset(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        asset_id: UUID,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, media_asset_id, speaker_label,
                   language, start_ms, end_ms, text, confidence, words, created_at
            FROM transcript_segments
            WHERE workspace_id = $1 AND media_asset_id = $2
            ORDER BY start_ms ASC
            """,
            ctx.workspace_id,
            asset_id,
        )
        return [dict(r) for r in rows]





class RelationshipRepository:
    """Workspace-scoped repository for agent relationships & permission tiers."""

    async def upsert(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        target_user_id: UUID,
        relationship_type: str,
        permission_tier: str,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO relationships (
                workspace_id, agent_id, user_id, relationship_type, permission_tier
            )
            VALUES ($1, $2, $3, $4, $5)
            ON CONFLICT (workspace_id, agent_id, user_id)
            DO UPDATE SET
                relationship_type = EXCLUDED.relationship_type,
                permission_tier = EXCLUDED.permission_tier,
                updated_at = NOW()
            RETURNING id, workspace_id, agent_id, user_id, relationship_type, permission_tier,
                      created_at, updated_at
            """,
            ctx.workspace_id,
            agent_id,
            target_user_id,
            relationship_type,
            permission_tier,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="relationship.upserted",
            resource_type="relationship",
            resource_id=str(row["id"]),
            metadata={
                "agent_id": str(agent_id),
                "target_user_id": str(target_user_id),
                "permission_tier": permission_tier,
            },
        )
        return dict(row)

    async def list_for_agent(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, user_id, relationship_type, permission_tier,
                   created_at, updated_at
            FROM relationships
            WHERE workspace_id = $1 AND agent_id = $2
            ORDER BY created_at DESC
            """,
            ctx.workspace_id,
            agent_id,
        )
        return [dict(r) for r in rows]
