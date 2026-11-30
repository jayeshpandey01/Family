from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

import asyncpg
from fastapi import Depends, Header, HTTPException, Request, status

from app.core.auth import CurrentUser, get_current_user


@dataclass(frozen=True)
class TenantContext:
    """Verified tenant and actor context for repository and storage operations."""

    workspace_id: UUID
    user_id: UUID
    role: str
    correlation_id: str


def get_db_pool(request: Request) -> asyncpg.Pool:
    """Return the initialized asyncpg pool or raise 503."""
    pool: asyncpg.Pool | None = getattr(request.app.state.clients, "db_pool", None)
    if pool is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database pool is not initialized",
        )
    return pool


@asynccontextmanager
async def workspace_transaction(
    pool: asyncpg.Pool,
    workspace_id: UUID,
    user_id: UUID,
) -> AsyncIterator[tuple[asyncpg.Connection, str]]:
    """Acquire a transaction-scoped connection with RLS role and membership verification."""
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL ROLE paw_app")
        await conn.execute(
            "SELECT set_config('app.current_workspace_id', $1, true)",
            str(workspace_id),
        )
        role = await conn.fetchval(
            """
                SELECT role FROM memberships
                WHERE workspace_id = $1 AND user_id = $2
                """,
            workspace_id,
            user_id,
        )
        if role is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User is not a member of this workspace",
            )
        yield conn, str(role)


async def get_workspace_conn(
    workspace_id: UUID,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
) -> AsyncIterator[tuple[asyncpg.Connection, TenantContext]]:
    """FastAPI dependency yielding a workspace-scoped DB connection and TenantContext."""
    pool = get_db_pool(request)
    correlation_id = getattr(request.state, "correlation_id", "")
    async with workspace_transaction(pool, workspace_id, current_user.user_id) as (conn, role):
        ctx = TenantContext(
            workspace_id=workspace_id,
            user_id=current_user.user_id,
            role=role,
            correlation_id=correlation_id,
        )
        yield conn, ctx


async def get_workspace_conn_from_header(
    request: Request,
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    current_user: CurrentUser = Depends(get_current_user),
) -> AsyncIterator[tuple[asyncpg.Connection, TenantContext]]:
    """Resolve workspace_id from X-Workspace-Id header for canonical routes."""
    if not x_workspace_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing X-Workspace-Id header",
        )
    try:
        workspace_id = UUID(x_workspace_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid X-Workspace-Id UUID",
        ) from exc

    pool = get_db_pool(request)
    correlation_id = getattr(request.state, "correlation_id", "")
    async with workspace_transaction(pool, workspace_id, current_user.user_id) as (conn, role):
        ctx = TenantContext(
            workspace_id=workspace_id,
            user_id=current_user.user_id,
            role=role,
            correlation_id=correlation_id,
        )
        yield conn, ctx
