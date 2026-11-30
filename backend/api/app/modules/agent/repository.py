import json
from typing import Any
from uuid import UUID

import asyncpg

from app.core.db import TenantContext
from app.core.repository import AuditLogRepository


class ConversationRepository:
    """Workspace-scoped repository for conversations, messages, and action_events."""

    async def create_conversation(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        title: str = "",
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO conversations (workspace_id, agent_id, user_id, title, status)
            VALUES ($1, $2, $3, $4, 'active')
            RETURNING id, workspace_id, agent_id, user_id, title, status, created_at, updated_at
            """,
            ctx.workspace_id,
            agent_id,
            ctx.user_id,
            title,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="conversation.created",
            resource_type="conversation",
            resource_id=str(row["id"]),
            metadata={"agent_id": str(agent_id)},
        )
        return dict(row)

    async def get_conversation(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, user_id, title, status, created_at, updated_at
            FROM conversations
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            conversation_id,
        )
        return dict(row) if row else None

    async def add_message(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
        agent_id: UUID,
        sender_type: str,
        content: str,
        turn_id: UUID,
        sender_user_id: UUID | None = None,
        citations: list[dict[str, Any]] | None = None,
        unknown_acknowledged: bool = False,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO messages (
                workspace_id, conversation_id, agent_id, sender_type, sender_user_id,
                content, citations, unknown_acknowledged, turn_id
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, $9)
            RETURNING id, workspace_id, conversation_id, agent_id, sender_type, sender_user_id,
                      content, citations, unknown_acknowledged, turn_id, created_at
            """,
            ctx.workspace_id,
            conversation_id,
            agent_id,
            sender_type,
            sender_user_id,
            content,
            json.dumps(citations or []),
            unknown_acknowledged,
            turn_id,
        )
        return dict(row)

    async def list_messages(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, conversation_id, agent_id, sender_type, sender_user_id,
                   content, citations, unknown_acknowledged, turn_id, created_at
            FROM messages
            WHERE workspace_id = $1 AND conversation_id = $2
            ORDER BY created_at ASC
            LIMIT $3
            """,
            ctx.workspace_id,
            conversation_id,
            min(max(limit, 1), 200),
        )
        return [dict(r) for r in rows]

    async def record_action_event(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
        agent_id: UUID,
        turn_id: UUID,
        action_type: str,
        payload: dict[str, Any],
        validation_status: str,
        rejection_reason: str | None = None,
    ) -> dict[str, Any]:
        row = await conn.fetchrow(
            """
            INSERT INTO action_events (
                workspace_id, conversation_id, agent_id, turn_id, action_type,
                payload, validation_status, rejection_reason
            )
            VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8)
            RETURNING id, workspace_id, conversation_id, agent_id, turn_id, action_type,
                      payload, validation_status, rejection_reason, created_at
            """,
            ctx.workspace_id,
            conversation_id,
            agent_id,
            turn_id,
            action_type,
            json.dumps(payload),
            validation_status,
            rejection_reason,
        )
        if validation_status == "rejected":
            await AuditLogRepository().append(
                conn,
                ctx,
                action="agent.action_rejected",
                resource_type="action_event",
                resource_id=str(row["id"]),
                metadata={"action_type": action_type, "reason": rejection_reason},
            )
        return dict(row)

    async def list_action_events(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
    ) -> list[dict[str, Any]]:
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, conversation_id, agent_id, turn_id, action_type,
                   payload, validation_status, rejection_reason, created_at
            FROM action_events
            WHERE workspace_id = $1 AND conversation_id = $2
            ORDER BY created_at ASC
            """,
            ctx.workspace_id,
            conversation_id,
        )
        return [dict(r) for r in rows]
