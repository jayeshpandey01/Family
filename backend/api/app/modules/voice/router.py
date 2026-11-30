from datetime import datetime
from typing import Literal
from uuid import UUID

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.consent import (
    _record_denied_audit,
    is_consent_currently_active,
    require_active_consent,
)
from app.core.db import (
    TenantContext,
    get_db_pool,
    get_workspace_conn_from_header,
)
from app.core.queue import RedisStreamEnqueuer
from app.core.repository import (
    AgentRepository,
    AuditLogRepository,
    ConsentRepository,
    MediaAssetRepository,
)
from app.core.storage import S3StorageService
from app.modules.voice.repository import VoiceRepository

router = APIRouter(prefix="/voice", tags=["voice"])
voice_workspaces_router = APIRouter(prefix="/workspaces", tags=["voice"])
canonical_voice_router = APIRouter(prefix="/voice", tags=["voice"])

INDIC_LANGS = {"hi", "mr", "bn", "gu", "ta", "te", "kn", "ml", "or", "pa", "as"}


class CreateVoiceProfileRequest(BaseModel):
    display_name: str = Field(default="Default Voice", min_length=1, max_length=120)
    reference_media_asset_id: UUID
    reference_text: str = Field(default="", max_length=1000)
    language: str = Field(default="en", min_length=2, max_length=16)
    provider: Literal["indicf5", "chatterbox", "chatterbox_turbo", "indic_parler_tts", "stub"] | None = None


class CanonicalCreateVoiceProfileRequest(CreateVoiceProfileRequest):
    agent_id: UUID


class VoiceProfileOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    storage_key: str
    status: str
    display_name: str
    reference_media_asset_id: UUID | None = None
    reference_text: str
    language: str
    provider: str
    sample_rate_hz: int
    duration_ms: int | None = None
    created_at: datetime
    updated_at: datetime


class CreateVoiceProfileResponse(BaseModel):
    profile: VoiceProfileOut
    job_id: UUID


class GenerateVoiceRequest(BaseModel):
    voice_profile_id: UUID
    text: str = Field(min_length=1, max_length=2000)
    language: str = Field(default="en", min_length=2, max_length=16)
    provider: Literal["indicf5", "chatterbox", "chatterbox_turbo", "indic_parler_tts", "stub"] | None = None
    style_prompt: str | None = Field(default=None, max_length=300)


class CanonicalGenerateVoiceRequest(GenerateVoiceRequest):
    agent_id: UUID


class VoiceJobOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    voice_profile_id: UUID
    requested_by_user_id: UUID
    job_type: str
    provider: str
    language: str
    input_text: str
    style_prompt: str | None = None
    output_storage_key: str | None = None
    duration_ms: int | None = None
    rtf: float | None = None
    ttfa_ms: float | None = None
    status: str
    error_message: str | None = None
    correlation_id: str
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    download_url: str | None = None


def _default_provider(language: str, style_prompt: str | None = None) -> str:
    lang = language.lower().strip()
    if style_prompt and lang in INDIC_LANGS:
        return "indic_parler_tts"
    return "indicf5" if lang in INDIC_LANGS else "chatterbox_turbo"


async def _ensure_voice_consent(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    request: Request,
) -> None:
    latest = await ConsentRepository().get_latest(conn, ctx, agent_id, "voice_cloning")
    if not is_consent_currently_active(latest):
        await _record_denied_audit(get_db_pool(request), ctx, agent_id, "voice_cloning")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"detail": "Consent required or revoked", "consent_type": "voice_cloning"},
        )


async def _create_profile_impl(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    body: CreateVoiceProfileRequest,
    request: Request,
) -> CreateVoiceProfileResponse:
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    asset = await MediaAssetRepository().get_by_id(conn, ctx, body.reference_media_asset_id)
    if asset is None or asset["agent_id"] != agent_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Reference media asset not found",
        )
    if asset["asset_type"] not in {"audio", "video"}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Reference media asset must be audio or video",
        )

    provider = body.provider or _default_provider(body.language)
    repo = VoiceRepository()
    profile = await repo.create_profile(
        conn,
        ctx,
        agent_id=agent_id,
        display_name=body.display_name,
        reference_media_asset_id=body.reference_media_asset_id,
        reference_text=body.reference_text,
        language=body.language,
        provider=provider,
    )
    job = await repo.create_job(
        conn,
        ctx,
        agent_id=agent_id,
        voice_profile_id=profile["id"],
        job_type="voice.profile_prepare",
        provider=provider,
        language=body.language,
    )
    await AuditLogRepository().append(
        conn,
        ctx,
        action="voice.profile_requested",
        resource_type="voice_profile",
        resource_id=str(profile["id"]),
        metadata={"language": body.language, "provider": provider},
    )

    redis_client = getattr(request.app.state.clients, "redis", None)
    if redis_client is not None:
        enqueuer = RedisStreamEnqueuer(redis_client, get_settings().JOB_STREAM_KEY)
        await enqueuer.enqueue(
            job_type="voice.profile_prepare",
            payload={
                "voice_job_id": str(job["id"]),
                "workspace_id": str(ctx.workspace_id),
                "agent_id": str(agent_id),
                "voice_profile_id": str(profile["id"]),
                "reference_media_asset_id": str(body.reference_media_asset_id),
            },
            idempotency_key=f"vprep:{profile['id']}",
            correlation_id=ctx.correlation_id,
        )

    return CreateVoiceProfileResponse(profile=VoiceProfileOut(**profile), job_id=job["id"])


async def _generate_voice_impl(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    body: GenerateVoiceRequest,
    request: Request,
) -> VoiceJobOut:
    repo = VoiceRepository()
    profile = await repo.get_profile(conn, ctx, body.voice_profile_id)
    if profile is None or profile["agent_id"] != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice profile not found")
    if profile["status"] != "ready":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Voice profile status is '{profile['status']}', expected 'ready'",
        )

    provider = body.provider or _default_provider(body.language, body.style_prompt)
    job = await repo.create_job(
        conn,
        ctx,
        agent_id=agent_id,
        voice_profile_id=body.voice_profile_id,
        job_type="voice.synthesize",
        provider=provider,
        language=body.language,
        input_text=body.text,
        style_prompt=body.style_prompt,
    )

    redis_client = getattr(request.app.state.clients, "redis", None)
    if redis_client is not None:
        enqueuer = RedisStreamEnqueuer(redis_client, get_settings().JOB_STREAM_KEY)
        await enqueuer.enqueue(
            job_type="voice.synthesize",
            payload={
                "voice_job_id": str(job["id"]),
                "workspace_id": str(ctx.workspace_id),
                "agent_id": str(agent_id),
                "voice_profile_id": str(body.voice_profile_id),
            },
            idempotency_key=f"vsynth:{job['id']}",
            correlation_id=ctx.correlation_id,
        )

    return VoiceJobOut(**job)


@router.get("/status")
async def voice_status() -> dict[str, str]:
    """Status endpoint for the voice engine module."""
    return {"module": "voice", "status": "ready"}


@canonical_voice_router.post(
    "/profiles", response_model=CreateVoiceProfileResponse, status_code=status.HTTP_201_CREATED
)
async def canonical_create_profile(
    body: CanonicalCreateVoiceProfileRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> CreateVoiceProfileResponse:
    conn, ctx = db
    await _ensure_voice_consent(conn, ctx, body.agent_id, request)
    return await _create_profile_impl(conn, ctx, body.agent_id, body, request)


@canonical_voice_router.get("/profiles", response_model=list[VoiceProfileOut])
async def canonical_list_profiles(
    agent_id: UUID | None = None,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[VoiceProfileOut]:
    conn, ctx = db
    rows = await VoiceRepository().list_profiles(conn, ctx, agent_id=agent_id)
    return [VoiceProfileOut(**r) for r in rows]


@canonical_voice_router.post(
    "/generate", response_model=VoiceJobOut, status_code=status.HTTP_202_ACCEPTED
)
async def canonical_generate_voice(
    body: CanonicalGenerateVoiceRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> VoiceJobOut:
    conn, ctx = db
    await _ensure_voice_consent(conn, ctx, body.agent_id, request)
    return await _generate_voice_impl(conn, ctx, body.agent_id, body, request)


@canonical_voice_router.get("/jobs", response_model=list[VoiceJobOut])
async def canonical_list_voice_jobs(
    agent_id: UUID | None = None,
    status_filter: Literal["queued", "running", "completed", "failed"] | None = None,
    limit: int = 50,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[VoiceJobOut]:
    conn, ctx = db
    rows = await VoiceRepository().list_jobs(
        conn, ctx, agent_id=agent_id, status_filter=status_filter, limit=limit
    )
    return [VoiceJobOut(**r) for r in rows]


@canonical_voice_router.get("/jobs/{job_id}", response_model=VoiceJobOut)
async def canonical_get_voice_job(
    job_id: UUID,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> VoiceJobOut:
    conn, ctx = db
    row = await VoiceRepository().get_job(conn, ctx, job_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Voice job not found")

    download_url: str | None = None
    if row["status"] == "completed" and row.get("output_storage_key"):
        await _ensure_voice_consent(conn, ctx, row["agent_id"], request)
        storage = S3StorageService(get_settings(), s3_client=request.app.state.clients.s3)
        download_url = await storage.generate_presigned_get(conn, ctx, row["output_storage_key"])

    return VoiceJobOut(**row, download_url=download_url)


class ClientVoiceMetricsRequest(BaseModel):
    agent_id: UUID
    turn_id: UUID
    conversation_id: UUID | None = None
    language: str = Field(default="en", max_length=16)
    client_ttfa_ms: float = Field(ge=0.0)
    chunk_interarrival_p95_ms: float = Field(ge=0.0)
    underrun_count: int = Field(ge=0)


@canonical_voice_router.post("/metrics/client", status_code=status.HTTP_204_NO_CONTENT)
async def report_client_voice_metrics(
    body: ClientVoiceMetricsRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> None:
    """Persist browser AudioWorklet telemetry (TTFA, p95 jitter, underruns)."""
    conn, ctx = db
    await conn.execute(
        """
        INSERT INTO voice_stream_metrics (
            workspace_id, agent_id, conversation_id, turn_id, language,
            client_ttfa_ms, chunk_interarrival_p95_ms, underrun_count
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
        ON CONFLICT (workspace_id, turn_id)
        DO UPDATE SET
            client_ttfa_ms = EXCLUDED.client_ttfa_ms,
            chunk_interarrival_p95_ms = EXCLUDED.chunk_interarrival_p95_ms,
            underrun_count = EXCLUDED.underrun_count
        """,
        ctx.workspace_id,
        body.agent_id,
        body.conversation_id,
        body.turn_id,
        body.language,
        body.client_ttfa_ms,
        body.chunk_interarrival_p95_ms,
        body.underrun_count,
    )


@voice_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/voice/profiles",
    response_model=CreateVoiceProfileResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_voice_profile(
    agent_id: UUID,
    body: CreateVoiceProfileRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("voice_cloning")
    ),
) -> CreateVoiceProfileResponse:
    conn, ctx = db
    return await _create_profile_impl(conn, ctx, agent_id, body, request)


@voice_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/voice/generate",
    response_model=VoiceJobOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def generate_voice(
    agent_id: UUID,
    body: GenerateVoiceRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("voice_cloning")
    ),
) -> VoiceJobOut:
    conn, ctx = db
    return await _generate_voice_impl(conn, ctx, agent_id, body, request)
