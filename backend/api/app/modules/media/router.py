import asyncio
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
from botocore.exceptions import ClientError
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
    get_workspace_conn,
    get_workspace_conn_from_header,
)
from app.core.media_validation import (
    ALLOWED_MEDIA_SPECS,
    PURPOSE_TO_CONSENT,
    validate_magic_bytes,
    validate_upload_metadata,
)
from app.core.queue import RedisStreamEnqueuer
from app.core.repository import (
    AgentRepository,
    AuditLogRepository,
    ConsentRepository,
    MediaAssetRepository,
    MediaJobRepository,
    MediaProvenanceRepository,
)
from app.core.storage import S3StorageService, build_media_storage_key

router = APIRouter(prefix="/media", tags=["media"])
media_workspaces_router = APIRouter(prefix="/workspaces", tags=["media"])
canonical_media_router = APIRouter(tags=["media"])


class PresignedUploadRequest(BaseModel):
    asset_type: Literal["photo", "video", "audio"]
    filename: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=3, max_length=128)
    byte_size: int = Field(ge=1)
    sha256_checksum: str | None = Field(default=None, max_length=128)


class CanonicalUploadInitRequest(PresignedUploadRequest):
    agent_id: UUID
    purpose: Literal["memory", "avatar", "voice"] = "memory"


class PresignedUploadResponse(BaseModel):
    asset_id: UUID
    storage_key: str
    upload_url: str
    expires_in: int


class PresignedDownloadResponse(BaseModel):
    asset_id: UUID
    storage_key: str
    download_url: str
    expires_in: int


class CompleteUploadRequest(BaseModel):
    asset_id: UUID
    sha256_checksum: str | None = Field(default=None, max_length=128)
    trigger_ingest: bool = True


class CanonicalCompleteUploadRequest(CompleteUploadRequest):
    agent_id: UUID


class MediaJobOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    media_asset_id: UUID
    job_type: str
    status: str
    extracted_audio_key: str | None = None
    frame_count: int = 0
    segment_count: int = 0
    duration_ms: int | None = None
    error_message: str | None = None
    correlation_id: str
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


class CompleteUploadResponse(BaseModel):
    asset_id: UUID
    status: str
    media_job: MediaJobOut | None = None


class MediaFrameOut(BaseModel):
    id: UUID
    frame_index: int
    timestamp_ms: int
    storage_key: str
    width: int
    height: int
    sharpness_score: float | None = None
    download_url: str | None = None


class TranscriptSegmentOut(BaseModel):
    id: UUID
    media_asset_id: UUID
    start_ms: int
    end_ms: int
    speaker_label: str
    language: str
    text: str
    confidence: float | None = None
    words: list[dict[str, Any]] | str = Field(default_factory=list)


class MediaProvenanceResponse(BaseModel):
    media_asset: dict[str, Any]
    frames: list[MediaFrameOut]
    transcript_segments: list[TranscriptSegmentOut]


@router.get("/status")
async def media_status() -> dict[str, str]:
    """Status endpoint for the media intelligence module."""
    return {"module": "media", "status": "ready"}


async def _init_upload_impl(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    body: PresignedUploadRequest,
    request: Request,
    enforce_mime_rules: bool = True,
) -> PresignedUploadResponse:
    if enforce_mime_rules:
        validate_upload_metadata(body.asset_type, body.mime_type, body.byte_size)

    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    asset_id = uuid4()
    try:
        storage_key = build_media_storage_key(ctx.workspace_id, agent_id, asset_id, body.filename)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    await MediaAssetRepository().create_pending(
        conn,
        ctx,
        asset_id=asset_id,
        agent_id=agent_id,
        asset_type=body.asset_type,
        storage_key=storage_key,
        mime_type=body.mime_type,
        byte_size=body.byte_size,
        sha256_checksum=body.sha256_checksum,
    )

    storage = S3StorageService(get_settings(), s3_client=request.app.state.clients.s3)
    upload_url = await storage.generate_presigned_put(
        conn,
        ctx,
        storage_key=storage_key,
        content_type=body.mime_type,
        max_bytes=body.byte_size,
    )
    return PresignedUploadResponse(
        asset_id=asset_id,
        storage_key=storage_key,
        upload_url=upload_url,
        expires_in=300,
    )


async def _complete_upload_impl(
    conn: asyncpg.Connection,
    ctx: TenantContext,
    agent_id: UUID,
    body: CompleteUploadRequest,
    request: Request,
    verify_magic: bool = True,
) -> CompleteUploadResponse:
    asset = await MediaAssetRepository().get_by_id(conn, ctx, body.asset_id)
    if asset is None or asset["agent_id"] != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    settings = get_settings()
    s3_client = request.app.state.clients.s3
    try:
        head = await asyncio.to_thread(
            s3_client.head_object,
            Bucket=settings.S3_BUCKET,
            Key=asset["storage_key"],
        )
    except ClientError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded object not found in storage",
        ) from exc

    actual_size = int(head.get("ContentLength", 0))
    max_allowed = ALLOWED_MEDIA_SPECS.get(asset["asset_type"], {}).get(
        asset["mime_type"], 500 * 1024 * 1024
    )
    if actual_size <= 0 or actual_size > max_allowed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Uploaded object size {actual_size} is invalid (max {max_allowed})",
        )

    if verify_magic and asset["mime_type"] in {
        "image/jpeg",
        "image/png",
        "image/webp",
        "video/mp4",
        "video/quicktime",
        "video/webm",
        "audio/wav",
        "audio/mpeg",
        "audio/mp4",
        "audio/ogg",
    }:
        obj_head = await asyncio.to_thread(
            s3_client.get_object,
            Bucket=settings.S3_BUCKET,
            Key=asset["storage_key"],
            Range="bytes=0-31",
        )
        header_bytes = await asyncio.to_thread(obj_head["Body"].read)
        validate_magic_bytes(asset["mime_type"], header_bytes)

    updated = await MediaAssetRepository().mark_uploaded(
        conn, ctx, body.asset_id, sha256_checksum=body.sha256_checksum
    )
    await AuditLogRepository().append(
        conn,
        ctx,
        action="media.upload_completed",
        resource_type="media_asset",
        resource_id=str(body.asset_id),
        metadata={"storage_key": asset["storage_key"], "trigger_ingest": body.trigger_ingest},
    )

    media_job_out: MediaJobOut | None = None
    if body.trigger_ingest:
        job_row = await MediaJobRepository().create_job(conn, ctx, agent_id, body.asset_id)
        redis_client = getattr(request.app.state.clients, "redis", None)
        if redis_client is not None:
            enqueuer = RedisStreamEnqueuer(redis_client, settings.JOB_STREAM_KEY)
            await enqueuer.enqueue(
                job_type="media.ingest",
                payload={
                    "media_job_id": str(job_row["id"]),
                    "workspace_id": str(ctx.workspace_id),
                    "agent_id": str(agent_id),
                    "media_asset_id": str(body.asset_id),
                },
                idempotency_key=f"media_ingest:{body.asset_id}",
                correlation_id=ctx.correlation_id,
            )
        media_job_out = MediaJobOut(**job_row)

    return CompleteUploadResponse(
        asset_id=body.asset_id,
        status=updated["status"] if updated else "uploaded",
        media_job=media_job_out,
    )


@canonical_media_router.post(
    "/uploads/init",
    response_model=PresignedUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def canonical_init_upload(
    body: CanonicalUploadInitRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> PresignedUploadResponse:
    conn, ctx = db
    consent_type = PURPOSE_TO_CONSENT[body.purpose]
    latest = await ConsentRepository().get_latest(conn, ctx, body.agent_id, consent_type)
    if not is_consent_currently_active(latest):
        await _record_denied_audit(get_db_pool(request), ctx, body.agent_id, consent_type)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"detail": "Consent required or revoked", "consent_type": consent_type},
        )
    return await _init_upload_impl(conn, ctx, body.agent_id, body, request, enforce_mime_rules=True)


@canonical_media_router.post(
    "/uploads/complete",
    response_model=CompleteUploadResponse,
)
async def canonical_complete_upload(
    body: CanonicalCompleteUploadRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> CompleteUploadResponse:
    conn, ctx = db
    return await _complete_upload_impl(conn, ctx, body.agent_id, body, request, verify_magic=True)


@canonical_media_router.get(
    "/media/jobs",
    response_model=list[MediaJobOut],
)
async def canonical_list_media_jobs(
    agent_id: UUID | None = None,
    status_filter: Literal["queued", "running", "completed", "failed"] | None = None,
    limit: int = 50,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> list[MediaJobOut]:
    conn, ctx = db
    rows = await MediaJobRepository().list_jobs(
        conn, ctx, agent_id=agent_id, status_filter=status_filter, limit=limit
    )
    return [MediaJobOut(**r) for r in rows]


@media_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/media/uploads/init",
    response_model=PresignedUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def init_consented_upload(
    agent_id: UUID,
    body: PresignedUploadRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("memory_ingestion")
    ),
) -> PresignedUploadResponse:
    conn, ctx = db
    return await _init_upload_impl(conn, ctx, agent_id, body, request, enforce_mime_rules=True)


@media_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/media/uploads/complete",
    response_model=CompleteUploadResponse,
)
async def complete_consented_upload(
    agent_id: UUID,
    body: CompleteUploadRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("memory_ingestion")
    ),
) -> CompleteUploadResponse:
    conn, ctx = db
    return await _complete_upload_impl(conn, ctx, agent_id, body, request, verify_magic=False)


@media_workspaces_router.get(
    "/{workspace_id}/media/jobs",
    response_model=list[MediaJobOut],
)
async def list_workspace_media_jobs(
    agent_id: UUID | None = None,
    status_filter: Literal["queued", "running", "completed", "failed"] | None = None,
    limit: int = 50,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> list[MediaJobOut]:
    conn, ctx = db
    rows = await MediaJobRepository().list_jobs(
        conn, ctx, agent_id=agent_id, status_filter=status_filter, limit=limit
    )
    return [MediaJobOut(**r) for r in rows]


@media_workspaces_router.get(
    "/{workspace_id}/media/jobs/{job_id}",
    response_model=MediaJobOut,
)
async def get_media_job(
    job_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> MediaJobOut:
    conn, ctx = db
    row = await MediaJobRepository().get_by_id(conn, ctx, job_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media job not found")
    return MediaJobOut(**row)


@media_workspaces_router.get(
    "/{workspace_id}/agents/{agent_id}/media/{asset_id}/provenance",
    response_model=MediaProvenanceResponse,
)
async def get_media_provenance(
    agent_id: UUID,
    asset_id: UUID,
    request: Request,
    include_urls: bool = False,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> MediaProvenanceResponse:
    conn, ctx = db
    asset = await MediaAssetRepository().get_by_id(conn, ctx, asset_id)
    if asset is None or asset["agent_id"] != agent_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    prov_repo = MediaProvenanceRepository()
    frame_rows = await prov_repo.list_frames_for_asset(conn, ctx, asset_id)
    segment_rows = await prov_repo.list_transcript_segments_for_asset(conn, ctx, asset_id)

    storage = (
        S3StorageService(get_settings(), s3_client=request.app.state.clients.s3)
        if include_urls
        else None
    )
    frames_out: list[MediaFrameOut] = []
    for f in frame_rows:
        dl_url: str | None = None
        if storage is not None:
            dl_url = await storage.generate_presigned_get(conn, ctx, f["storage_key"])
        frames_out.append(MediaFrameOut(**f, download_url=dl_url))

    return MediaProvenanceResponse(
        media_asset=asset,
        frames=frames_out,
        transcript_segments=[TranscriptSegmentOut(**s) for s in segment_rows],
    )


@media_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/media/presigned-upload",
    response_model=PresignedUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def issue_presigned_upload(
    agent_id: UUID,
    body: PresignedUploadRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> PresignedUploadResponse:
    conn, ctx = db
    return await _init_upload_impl(conn, ctx, agent_id, body, request, enforce_mime_rules=False)


@media_workspaces_router.get(
    "/{workspace_id}/media/{asset_id}/presigned-download",
    response_model=PresignedDownloadResponse,
)
async def issue_presigned_download(
    asset_id: UUID,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> PresignedDownloadResponse:
    conn, ctx = db
    asset = await MediaAssetRepository().get_by_id(conn, ctx, asset_id)
    if asset is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media asset not found")

    storage = S3StorageService(get_settings(), s3_client=request.app.state.clients.s3)
    download_url = await storage.generate_presigned_get(
        conn,
        ctx,
        storage_key=asset["storage_key"],
    )
    return PresignedDownloadResponse(
        asset_id=asset_id,
        storage_key=asset["storage_key"],
        download_url=download_url,
        expires_in=300,
    )
