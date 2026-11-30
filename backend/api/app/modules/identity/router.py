from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.auth import CurrentUser, get_current_user
from app.core.config import get_settings
from app.core.consent import CONSENT_TYPES, is_consent_currently_active
from app.core.db import TenantContext, get_db_pool, get_workspace_conn
from app.core.queue import RedisStreamEnqueuer
from app.core.repository import (
    AgentRepository,
    AuditLogRepository,
    ConsentRepository,
    DeletionJobRepository,
    MediaAssetRepository,
    RelationshipRepository,
    WorkspaceRepository,
)

router = APIRouter(prefix="/identity", tags=["identity"])
workspaces_router = APIRouter(prefix="/workspaces", tags=["workspaces"])


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")


class WorkspaceOut(BaseModel):
    id: UUID
    name: str
    slug: str
    status: str
    role: str | None = None
    created_at: datetime
    updated_at: datetime


class CreateAgentRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=120)
    persona_summary: str = Field(default="", max_length=2000)


class AgentOut(BaseModel):
    id: UUID
    workspace_id: UUID
    display_name: str
    persona_summary: str
    status: str
    created_by: UUID
    created_at: datetime
    updated_at: datetime


class RecordConsentRequest(BaseModel):
    consent_type: Literal[
        "visual_likeness", "voice_cloning", "memory_ingestion", "simulation_disclosure"
    ]
    status: Literal["granted", "revoked"]
    scope: dict[str, Any] = Field(default_factory=dict)
    revocation_reason: str | None = Field(default=None, max_length=500)


class ConsentOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    granted_by_user_id: UUID
    consent_type: str
    scope: dict[str, Any] | str
    status: str
    granted_at: datetime
    revoked_at: datetime | None = None
    revocation_reason: str | None = None


class AuditLogOut(BaseModel):
    id: UUID
    workspace_id: UUID
    actor_user_id: UUID | None = None
    action: str
    resource_type: str
    resource_id: str
    correlation_id: str
    metadata: dict[str, Any] | str
    created_at: datetime


class ConsentSummaryItem(BaseModel):
    consent_type: str
    active: bool
    status: str | None = None
    granted_at: datetime | None = None
    revoked_at: datetime | None = None
    scope: dict[str, Any] | str = Field(default_factory=dict)


class DeletionJobOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID | None = None
    requested_by_user_id: UUID
    deletion_scope: str
    target_resource_id: UUID
    status: str
    summary: dict[str, Any] | str = Field(default_factory=dict)
    error_message: str | None = None
    correlation_id: str
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class DeletionAcceptedOut(BaseModel):
    deletion_job_id: UUID
    stream_job_id: str
    deletion_scope: str
    status: str = "queued"


class UpsertRelationshipRequest(BaseModel):
    user_id: UUID
    relationship_type: Literal["owner", "family", "friend", "guest"]
    permission_tier: Literal["full", "memory_limited", "public_only"]


class RelationshipOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    user_id: UUID
    relationship_type: str
    permission_tier: str
    created_at: datetime
    updated_at: datetime


class DevUserRequest(BaseModel):
    email: str = Field(default="dev@personalaiworld.local", min_length=3, max_length=255)
    display_name: str = Field(default="Dev User", min_length=1, max_length=120)


class DevUserOut(BaseModel):
    id: UUID
    email: str
    display_name: str


@router.get("/status")
async def identity_status() -> dict[str, str]:
    """Status endpoint for the identity & consent module."""
    return {"module": "identity", "status": "ready"}


@router.post("/dev-user", response_model=DevUserOut)
async def upsert_dev_user(body: DevUserRequest, request: Request) -> DevUserOut:
    """Dev-only helper to provision or fetch a local user row for X-User-Id."""
    if get_settings().ENVIRONMENT == "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dev user endpoint is disabled in production",
        )
    pool = get_db_pool(request)
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            INSERT INTO users (email, display_name)
            VALUES ($1, $2)
            ON CONFLICT (email) DO UPDATE SET display_name = EXCLUDED.display_name, updated_at = NOW()
            RETURNING id, email::text AS email, display_name
            """,
            body.email.lower(),
            body.display_name,
        )
    return DevUserOut(**dict(row))


@workspaces_router.post("", response_model=WorkspaceOut, status_code=status.HTTP_201_CREATED)
async def create_workspace(
    body: CreateWorkspaceRequest,
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
) -> WorkspaceOut:
    pool = get_db_pool(request)
    correlation_id = getattr(request.state, "correlation_id", "")
    try:
        row = await WorkspaceRepository().create_workspace(
            pool=pool,
            user_id=current_user.user_id,
            name=body.name,
            slug=body.slug,
            correlation_id=correlation_id,
        )
    except asyncpg.UniqueViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace slug already exists",
        ) from exc
    return WorkspaceOut(**row, role="owner")


@workspaces_router.get("", response_model=list[WorkspaceOut])
async def list_workspaces(
    request: Request,
    current_user: CurrentUser = Depends(get_current_user),
) -> list[WorkspaceOut]:
    pool = get_db_pool(request)
    rows = await WorkspaceRepository().list_for_user(pool, current_user.user_id)
    return [WorkspaceOut(**r) for r in rows]


@workspaces_router.post(
    "/{workspace_id}/agents", response_model=AgentOut, status_code=status.HTTP_201_CREATED
)
async def create_agent(
    body: CreateAgentRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> AgentOut:
    conn, ctx = db
    row = await AgentRepository().create(
        conn, ctx, display_name=body.display_name, persona_summary=body.persona_summary
    )
    return AgentOut(**row)


@workspaces_router.get("/{workspace_id}/agents", response_model=list[AgentOut])
async def list_agents(
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[AgentOut]:
    conn, ctx = db
    rows = await AgentRepository().list_in_workspace(conn, ctx)
    return [AgentOut(**r) for r in rows]


async def _enqueue_deletion_job(
    request: Request,
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID | None,
    deletion_scope: str,
    target_resource_id: UUID,
) -> tuple[dict[str, Any], str]:
    job_row = await DeletionJobRepository().create_job(
        conn,
        ctx,
        agent_id=agent_id,
        deletion_scope=deletion_scope,
        target_resource_id=target_resource_id,
    )
    redis_client = getattr(request.app.state.clients, "redis", None)
    stream_job_id = ""
    if redis_client is not None:
        enqueuer = RedisStreamEnqueuer(redis_client, get_settings().JOB_STREAM_KEY)
        stream_job_id = await enqueuer.enqueue(
            job_type="privacy.cascade_delete",
            payload={
                "deletion_job_id": str(job_row["id"]),
                "workspace_id": str(ctx.workspace_id),
                "agent_id": str(agent_id) if agent_id else None,
                "deletion_scope": deletion_scope,
                "target_resource_id": str(target_resource_id),
            },
            idempotency_key=f"del:{job_row['id']}",
            correlation_id=ctx.correlation_id,
        )
    return job_row, stream_job_id


@workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/consents",
    response_model=ConsentOut,
    status_code=status.HTTP_201_CREATED,
)
async def record_consent(
    agent_id: UUID,
    body: RecordConsentRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> ConsentOut:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    row = await ConsentRepository().record_consent(
        conn,
        ctx,
        agent_id=agent_id,
        consent_type=body.consent_type,
        status_value=body.status,
        scope=body.scope,
        revocation_reason=body.revocation_reason,
    )

    if body.status == "revoked" and body.consent_type in {
        "visual_likeness",
        "voice_cloning",
        "memory_ingestion",
    }:
        await _enqueue_deletion_job(
            request,
            conn,
            ctx,
            agent_id=agent_id,
            deletion_scope=body.consent_type,
            target_resource_id=agent_id,
        )

    return ConsentOut(**row)


@workspaces_router.get(
    "/{workspace_id}/agents/{agent_id}/consents/summary",
    response_model=list[ConsentSummaryItem],
)
async def get_consent_summary(
    agent_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[ConsentSummaryItem]:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    summary: list[ConsentSummaryItem] = []
    repo = ConsentRepository()
    for ctype in CONSENT_TYPES:
        latest = await repo.get_latest(conn, ctx, agent_id, ctype)
        summary.append(
            ConsentSummaryItem(
                consent_type=ctype,
                active=is_consent_currently_active(latest),
                status=latest["status"] if latest else None,
                granted_at=latest["granted_at"] if latest else None,
                revoked_at=latest["revoked_at"] if latest else None,
                scope=latest["scope"] if latest else {},
            )
        )
    return summary


@workspaces_router.delete(
    "/{workspace_id}/agents/{agent_id}",
    response_model=DeletionAcceptedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_agent_cascade(
    agent_id: UUID,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> DeletionAcceptedOut:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    job_row, stream_job_id = await _enqueue_deletion_job(
        request, conn, ctx, agent_id=agent_id, deletion_scope="agent_all", target_resource_id=agent_id
    )
    return DeletionAcceptedOut(
        deletion_job_id=job_row["id"],
        stream_job_id=stream_job_id,
        deletion_scope="agent_all",
    )


@workspaces_router.delete(
    "/{workspace_id}/agents/{agent_id}/media/{asset_id}",
    response_model=DeletionAcceptedOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def delete_media_asset_cascade(
    agent_id: UUID,
    asset_id: UUID,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> DeletionAcceptedOut:
    conn, ctx = db
    asset = await MediaAssetRepository().get_by_id(conn, ctx, asset_id)
    if asset is None or asset["agent_id"] != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    job_row, stream_job_id = await _enqueue_deletion_job(
        request,
        conn,
        ctx,
        agent_id=agent_id,
        deletion_scope="media_asset",
        target_resource_id=asset_id,
    )
    return DeletionAcceptedOut(
        deletion_job_id=job_row["id"],
        stream_job_id=stream_job_id,
        deletion_scope="media_asset",
    )


@workspaces_router.get("/{workspace_id}/deletion-jobs/{job_id}", response_model=DeletionJobOut)
async def get_deletion_job(
    job_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> DeletionJobOut:
    conn, ctx = db
    row = await DeletionJobRepository().get_by_id(conn, ctx, job_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deletion job not found")
    return DeletionJobOut(**row)


@workspaces_router.put(
    "/{workspace_id}/agents/{agent_id}/relationships",
    response_model=RelationshipOut,
)
async def upsert_relationship(
    agent_id: UUID,
    body: UpsertRelationshipRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> RelationshipOut:
    conn, ctx = db
    if ctx.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace owners or admins can manage relationships",
        )
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    row = await RelationshipRepository().upsert(
        conn,
        ctx,
        agent_id=agent_id,
        target_user_id=body.user_id,
        relationship_type=body.relationship_type,
        permission_tier=body.permission_tier,
    )
    return RelationshipOut(**row)


@workspaces_router.get(
    "/{workspace_id}/agents/{agent_id}/relationships",
    response_model=list[RelationshipOut],
)
async def list_relationships(
    agent_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[RelationshipOut]:
    conn, ctx = db
    if ctx.role not in {"owner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only workspace owners or admins can view relationships",
        )
    rows = await RelationshipRepository().list_for_agent(conn, ctx, agent_id)
    return [RelationshipOut(**r) for r in rows]


@workspaces_router.get(
    "/{workspace_id}/agents/{agent_id}/consents",
    response_model=list[ConsentOut],
)
async def list_consents(
    agent_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[ConsentOut]:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    rows = await ConsentRepository().list_for_agent(conn, ctx, agent_id)
    return [ConsentOut(**r) for r in rows]


@workspaces_router.get("/{workspace_id}/audit-logs", response_model=list[AuditLogOut])
async def list_audit_logs(
    limit: int = 50,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[AuditLogOut]:
    conn, ctx = db
    rows = await AuditLogRepository().list_recent(conn, ctx, limit=min(max(limit, 1), 200))
    return [AuditLogOut(**r) for r in rows]
