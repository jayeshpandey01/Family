from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.consent import require_active_consent
from app.core.db import TenantContext, get_workspace_conn, get_workspace_conn_from_header
from app.core.queue import RedisStreamEnqueuer
from app.modules.memory.repository import MemoryRepository

router = APIRouter(prefix="/memories", tags=["memory"])
memory_workspaces_router = APIRouter(prefix="/workspaces", tags=["memory"])
canonical_memory_router = APIRouter(prefix="/memories", tags=["memory"])


class IndexMemoriesRequest(BaseModel):
    media_asset_id: UUID | None = None


class MemorySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    agent_id: UUID | None = None
    memory_types: list[Literal["semantic", "episodic", "conversational"]] | None = None
    include_unverified: bool = True
    metadata_filter: dict[str, Any] = Field(default_factory=dict)
    limit: int = Field(default=10, ge=1, le=50)


class UpdateMemoryRequest(BaseModel):
    verification_status: Literal["candidate", "verified", "rejected"] | None = None
    visibility_tier: Literal["full", "memory_limited", "public_only"] | None = None


class MemorySourceOut(BaseModel):
    id: UUID
    memory_id: UUID
    media_asset_id: UUID | None = None
    transcript_segment_id: UUID | None = None
    source_start_ms: int | None = None
    source_end_ms: int | None = None
    quote: str | None = None
    speaker_label: str | None = None
    language: str | None = None
    segment_text: str | None = None
    asset_type: str | None = None
    storage_key: str | None = None
    created_at: datetime


class MemoryOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    memory_type: str
    content: str
    visibility_tier: str
    verification_status: str
    confidence: float
    occurred_at: datetime | None = None
    metadata: dict[str, Any] | str = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class MemorySearchResultOut(MemoryOut):
    rrf_score: float
    vector_score: float
    keyword_score: float
    sources: list[MemorySourceOut] = Field(default_factory=list)


@router.get("/status")
async def memory_status() -> dict[str, str]:
    """Status endpoint for the grounded memory module."""
    return {"module": "memory", "status": "ready"}


@memory_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/memories/index",
    status_code=status.HTTP_202_ACCEPTED,
)
async def index_memories(
    agent_id: UUID,
    request: Request,
    body: IndexMemoriesRequest | None = None,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("memory_ingestion")
    ),
) -> dict[str, str]:
    """Consent-gated memory extraction & indexing job enqueue."""
    _conn, ctx = db
    media_asset_id = body.media_asset_id if body else None
    redis_client = getattr(request.app.state.clients, "redis", None)
    job_id = ""
    if redis_client is not None:
        enqueuer = RedisStreamEnqueuer(redis_client, get_settings().JOB_STREAM_KEY)
        job_id = await enqueuer.enqueue(
            job_type="memory.index",
            payload={
                "workspace_id": str(ctx.workspace_id),
                "agent_id": str(agent_id),
                "media_asset_id": str(media_asset_id) if media_asset_id else None,
            },
            idempotency_key=f"mem_idx:{agent_id}:{media_asset_id or 'all'}",
            correlation_id=ctx.correlation_id,
        )
    return {
        "status": "queued",
        "job_id": job_id,
        "workspace_id": str(ctx.workspace_id),
        "agent_id": str(agent_id),
    }


@memory_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/memories/search",
    response_model=list[MemorySearchResultOut],
)
async def search_agent_memories(
    agent_id: UUID,
    body: MemorySearchRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[MemorySearchResultOut]:
    conn, ctx = db
    rows = await MemoryRepository().hybrid_search(
        conn,
        ctx,
        agent_id=agent_id,
        query=body.query,
        memory_types=body.memory_types,
        include_unverified=body.include_unverified,
        metadata_filter=body.metadata_filter,
        limit=body.limit,
    )
    return [MemorySearchResultOut(**r) for r in rows]


@canonical_memory_router.post("/search", response_model=list[MemorySearchResultOut])
async def canonical_search_memories(
    body: MemorySearchRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[MemorySearchResultOut]:
    if body.agent_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="agent_id is required for /v1/memories/search",
        )
    conn, ctx = db
    rows = await MemoryRepository().hybrid_search(
        conn,
        ctx,
        agent_id=body.agent_id,
        query=body.query,
        memory_types=body.memory_types,
        include_unverified=body.include_unverified,
        metadata_filter=body.metadata_filter,
        limit=body.limit,
    )
    return [MemorySearchResultOut(**r) for r in rows]


@canonical_memory_router.get("", response_model=list[MemoryOut])
async def canonical_list_memories(
    agent_id: UUID,
    limit: int = 50,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[MemoryOut]:
    conn, ctx = db
    rows = await MemoryRepository().list_memories(conn, ctx, agent_id=agent_id, limit=limit)
    return [MemoryOut(**r) for r in rows]


@canonical_memory_router.get("/{memory_id}", response_model=MemoryOut)
async def canonical_get_memory(
    memory_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> MemoryOut:
    conn, ctx = db
    row = await MemoryRepository().get_memory(conn, ctx, memory_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    return MemoryOut(**row)


@canonical_memory_router.patch("/{memory_id}", response_model=MemoryOut)
async def canonical_update_memory(
    memory_id: UUID,
    body: UpdateMemoryRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> MemoryOut:
    conn, ctx = db
    row = await MemoryRepository().update_memory(
        conn,
        ctx,
        memory_id,
        verification_status=body.verification_status,
        visibility_tier=body.visibility_tier,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    return MemoryOut(**row)


@canonical_memory_router.get("/{memory_id}/sources", response_model=list[MemorySourceOut])
async def canonical_get_memory_sources(
    memory_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[MemorySourceOut]:
    conn, ctx = db
    rows = await MemoryRepository().get_memory_sources(conn, ctx, memory_id)
    if rows is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Memory not found")
    return [MemorySourceOut(**r) for r in rows]
