import json
from typing import Any, Literal
from uuid import UUID, uuid4

import asyncpg
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.consent import require_active_consent
from app.core.db import TenantContext
from app.core.queue import RedisStreamEnqueuer
from app.core.repository import MediaAssetRepository
from app.core.storage import S3StorageService

router = APIRouter(prefix="/avatar", tags=["avatar"])
avatar_workspaces_router = APIRouter(prefix="/workspaces", tags=["avatar"])


class AvatarBuildRequest(BaseModel):
    media_asset_ids: list[UUID] = Field(default_factory=list)
    mode: Literal["vrm_3d", "liveportrait_2d"] = "vrm_3d"


@router.get("/status")
async def avatar_status() -> dict[str, str]:
    """Status endpoint for the avatar & world module."""
    return {"module": "avatar", "status": "ready"}


@avatar_workspaces_router.post("/{workspace_id}/agents/{agent_id}/avatar/build")
async def trigger_avatar_build(
    agent_id: UUID,
    request: Request,
    body: AvatarBuildRequest | None = None,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("visual_likeness")
    ),
) -> dict[str, Any]:
    """Consent-gated avatar reconstruction endpoint enforcing MediaPipe quality gate."""
    conn, ctx = db
    mode = body.mode if body else "vrm_3d"
    job_id: str | None = None
    avatar_version_id: str | None = None

    if body and body.media_asset_ids:
        assets = await MediaAssetRepository().get_many_by_ids(conn, ctx, body.media_asset_ids)
        if len(assets) != len(set(body.media_asset_ids)):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="One or more media assets not found",
            )
        for asset in assets:
            qmeta = asset.get("quality_metadata")
            if isinstance(qmeta, str):
                qmeta = json.loads(qmeta)
            gate = (qmeta or {}).get("quality_gate", {})
            if asset["status"] != "validated" or not gate.get("passed", False):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Media asset {asset['id']} failed or has not passed quality gate",
                )

        avatar_version_id = str(uuid4())
        clients = getattr(request.app.state, "clients", None)
        redis_client = getattr(clients, "redis", None)
        if redis_client is not None:
            enqueuer = RedisStreamEnqueuer(redis_client, get_settings().JOB_STREAM_KEY)
            job_id = await enqueuer.enqueue(
                job_type="avatar.reconstruct",
                payload={
                    "mode": mode,
                    "workspace_id": str(ctx.workspace_id),
                    "agent_id": str(agent_id),
                    "media_asset_id": str(body.media_asset_ids[0]),
                    "avatar_version_id": avatar_version_id,
                },
                idempotency_key=f"avatar:{agent_id}:{body.media_asset_ids[0]}:{mode}:{avatar_version_id}",
                correlation_id=ctx.correlation_id,
            )

    resp: dict[str, Any] = {
        "status": "accepted",
        "workspace_id": str(ctx.workspace_id),
        "agent_id": str(agent_id),
        "consent_type": "visual_likeness",
        "mode": mode,
    }
    if avatar_version_id is not None:
        resp["avatar_version_id"] = avatar_version_id
    if job_id is not None:
        resp["job_id"] = job_id
    return resp


@avatar_workspaces_router.get("/{workspace_id}/agents/{agent_id}/avatar/manifest")
async def get_avatar_manifest(
    agent_id: UUID,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(
        require_active_consent("visual_likeness")
    ),
) -> dict[str, Any]:
    """Consent-gated avatar manifest returning presigned .vrm URL if built."""
    conn, ctx = db
    row = await conn.fetchrow(
        """
        SELECT id, storage_key, format, status, created_at
        FROM avatar_versions
        WHERE workspace_id = $1 AND agent_id = $2 AND status = 'ready'
        ORDER BY (format = 'vrm') DESC, created_at DESC
        LIMIT 1
        """,
        ctx.workspace_id,
        agent_id,
    )
    if row is None:
        return {
            "status": "not_built",
            "workspace_id": str(ctx.workspace_id),
            "agent_id": str(agent_id),
            "avatar_url": None,
        }

    clients = getattr(request.app.state, "clients", None)
    s3_client = getattr(clients, "s3", None)
    avatar_url = await S3StorageService(get_settings(), s3_client).generate_presigned_get(
        conn, ctx, str(row["storage_key"]), expires_in=900
    )
    return {
        "status": "ready",
        "workspace_id": str(ctx.workspace_id),
        "agent_id": str(agent_id),
        "avatar_version_id": str(row["id"]),
        "format": str(row["format"]),
        "avatar_url": avatar_url,
    }
