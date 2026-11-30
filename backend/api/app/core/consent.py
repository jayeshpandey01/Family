import json
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import asyncpg
from fastapi import Depends, HTTPException, Request, status

from app.core.db import TenantContext, get_db_pool, get_workspace_conn, workspace_transaction
from app.core.repository import AuditLogRepository, ConsentRepository

CONSENT_TYPES = (
    "visual_likeness",
    "voice_cloning",
    "memory_ingestion",
    "simulation_disclosure",
)


def _parse_scope(raw_scope: Any) -> dict[str, Any]:
    if isinstance(raw_scope, dict):
        return raw_scope
    if isinstance(raw_scope, str):
        try:
            parsed = json.loads(raw_scope)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def is_consent_currently_active(row: dict[str, Any] | None) -> bool:
    """Return True only when the latest consent record is granted, unrevoked, and unexpired."""
    if row is None:
        return False
    if row.get("status") != "granted" or row.get("revoked_at") is not None:
        return False

    scope = _parse_scope(row.get("scope"))
    expires_at_raw = scope.get("expires_at")
    if isinstance(expires_at_raw, str) and expires_at_raw:
        try:
            expires_at = datetime.fromisoformat(expires_at_raw)
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if expires_at <= datetime.now(UTC):
                return False
        except ValueError:
            return False
    return True


async def _record_denied_audit(
    pool: asyncpg.Pool,
    ctx: TenantContext,
    agent_id: UUID,
    consent_type: str,
) -> None:
    """Persist consent.check_denied in an independent committed transaction."""
    async with workspace_transaction(pool, ctx.workspace_id, ctx.user_id) as (audit_conn, _):
        await AuditLogRepository().append(
            audit_conn,
            ctx,
            action="consent.check_denied",
            resource_type="agent_consent",
            resource_id=str(agent_id),
            metadata={"consent_type": consent_type},
        )


def require_active_consent(
    consent_type: str,
) -> Callable[..., Coroutine[Any, Any, tuple[asyncpg.Connection, TenantContext]]]:
    """FastAPI dependency factory enforcing active granular consent before handler execution."""

    async def _dependency(
        agent_id: UUID,
        request: Request,
        db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
    ) -> tuple[asyncpg.Connection, TenantContext]:
        conn, ctx = db
        latest = await ConsentRepository().get_latest(conn, ctx, agent_id, consent_type)
        if not is_consent_currently_active(latest):
            pool = get_db_pool(request)
            await _record_denied_audit(pool, ctx, agent_id, consent_type)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"detail": "Consent required or revoked", "consent_type": consent_type},
            )
        return conn, ctx

    return _dependency
