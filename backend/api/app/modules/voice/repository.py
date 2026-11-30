from typing import Any
from uuid import UUID, uuid4

import asyncpg

from app.core.db import TenantContext


class VoiceRepository:
    """Workspace-scoped repository for voice_profiles and voice_jobs."""

    async def create_profile(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        display_name: str,
        reference_media_asset_id: UUID,
        reference_text: str,
        language: str,
        provider: str,
    ) -> dict[str, Any]:
        profile_id = uuid4()
        storage_key = (
            f"workspaces/{ctx.workspace_id}/agents/{agent_id}/voice/profiles/{profile_id}/ref.wav"
        )
        row = await conn.fetchrow(
            """
            INSERT INTO voice_profiles (
                id, workspace_id, agent_id, storage_key, status,
                display_name, reference_media_asset_id, reference_text, language, provider
            )
            VALUES ($1, $2, $3, $4, 'preparing', $5, $6, $7, $8, $9)
            RETURNING id, workspace_id, agent_id, storage_key, status,
                      display_name, reference_media_asset_id, reference_text,
                      language, provider, sample_rate_hz, duration_ms, created_at, updated_at
            """,
            profile_id,
            ctx.workspace_id,
            agent_id,
            storage_key,
            display_name,
            reference_media_asset_id,
            reference_text,
            language,
            provider,
        )
        return dict(row)

    async def list_profiles(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID | None = None,
    ) -> list[dict[str, Any]]:
        if agent_id is not None:
            rows = await conn.fetch(
                """
                SELECT id, workspace_id, agent_id, storage_key, status,
                       display_name, reference_media_asset_id, reference_text,
                       language, provider, sample_rate_hz, duration_ms, created_at, updated_at
                FROM voice_profiles
                WHERE workspace_id = $1 AND agent_id = $2
                ORDER BY created_at DESC
                """,
                ctx.workspace_id,
                agent_id,
            )
        else:
            rows = await conn.fetch(
                """
                SELECT id, workspace_id, agent_id, storage_key, status,
                       display_name, reference_media_asset_id, reference_text,
                       language, provider, sample_rate_hz, duration_ms, created_at, updated_at
                FROM voice_profiles
                WHERE workspace_id = $1
                ORDER BY created_at DESC
                """,
                ctx.workspace_id,
            )
        return [dict(r) for r in rows]

    async def get_profile(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        profile_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, storage_key, status,
                   display_name, reference_media_asset_id, reference_text,
                   language, provider, sample_rate_hz, duration_ms, created_at, updated_at
            FROM voice_profiles
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            profile_id,
        )
        return dict(row) if row else None

    async def create_job(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        voice_profile_id: UUID,
        job_type: str,
        provider: str,
        language: str,
        input_text: str = "",
        style_prompt: str | None = None,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO voice_jobs (
                workspace_id, agent_id, voice_profile_id, requested_by_user_id,
                job_type, provider, language, input_text, style_prompt, status, correlation_id
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'queued', $10)
            RETURNING id, workspace_id, agent_id, voice_profile_id, requested_by_user_id,
                      job_type, provider, language, input_text, style_prompt,
                      output_storage_key, duration_ms, rtf, ttfa_ms, status,
                      error_message, correlation_id, created_at, started_at, completed_at
            """,
            ctx.workspace_id,
            agent_id,
            voice_profile_id,
            ctx.user_id,
            job_type,
            provider,
            language,
            input_text,
            style_prompt,
            ctx.correlation_id,
        )
        return dict(row)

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
            SELECT id, workspace_id, agent_id, voice_profile_id, requested_by_user_id,
                   job_type, provider, language, input_text, style_prompt,
                   output_storage_key, duration_ms, rtf, ttfa_ms, status,
                   error_message, correlation_id, created_at, started_at, completed_at
            FROM voice_jobs
            WHERE {where_clause}
            ORDER BY created_at DESC
            LIMIT ${len(params)}
            """,
            *params,
        )
        return [dict(r) for r in rows]

    async def get_job(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        job_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, voice_profile_id, requested_by_user_id,
                   job_type, provider, language, input_text, style_prompt,
                   output_storage_key, duration_ms, rtf, ttfa_ms, status,
                   error_message, correlation_id, created_at, started_at, completed_at
            FROM voice_jobs
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            job_id,
        )
        return dict(row) if row else None
