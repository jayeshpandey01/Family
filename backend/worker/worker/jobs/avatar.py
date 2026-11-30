import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import cv2

from worker.avatar.liveportrait import (
    DeterministicStubPortraitEngine,
    LivePortraitEngineProtocol,
    MediaPipePortraitCropper,
)
from worker.avatar.vrm import (
    DeterministicStubVrmBuilder,
    PhotoToUvProjector,
    VrmBuilderProtocol,
)
from worker.core.clients import WorkerClients
from worker.core.logging import get_logger
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)


class AvatarReconstructHandler:
    """Consent-verified avatar reconstruction handler (vrm_3d & liveportrait_2d)."""

    job_type = "avatar.reconstruct"

    def __init__(
        self,
        clients: WorkerClients,
        s3_bucket: str,
        engine: LivePortraitEngineProtocol | None = None,
        vrm_builder: VrmBuilderProtocol | None = None,
        default_portrait_path: str | Path | None = None,
    ) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket
        self._cropper = MediaPipePortraitCropper()
        self._engine: LivePortraitEngineProtocol = engine or DeterministicStubPortraitEngine()
        self._uv_projector = PhotoToUvProjector()
        self._vrm_builder: VrmBuilderProtocol = vrm_builder or DeterministicStubVrmBuilder()
        self._default_portrait_path = Path(
            default_portrait_path
            or Path(__file__).resolve().parents[2] / "assets" / "default_avatar_portrait.jpg"
        )

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        mode = str(payload.get("mode", "liveportrait_2d"))
        if mode == "3dgs":
            logger.info("avatar_3dgs_reserved_stub", job_id=ctx.job_id, payload=payload)
            return {"status": "stub", "mode": "3dgs"}

        if self._clients.db_pool is None or self._clients.s3 is None:
            raise RuntimeError("Worker clients (db_pool, s3) are not initialized")

        workspace_id = UUID(payload["workspace_id"])
        agent_id = UUID(payload["agent_id"])
        raw_asset_id = payload.get("media_asset_id")
        media_asset_id = UUID(raw_asset_id) if raw_asset_id else None
        avatar_version_id = UUID(payload.get("avatar_version_id") or str(uuid4()))

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )
                consent = await conn.fetchrow(
                    """
                    SELECT status
                    FROM agent_consents
                    WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = 'visual_likeness'
                    ORDER BY granted_at DESC
                    LIMIT 1
                    """,
                    workspace_id,
                    agent_id,
                )
                if consent is None or consent["status"] != "granted":
                    await conn.execute(
                        """
                        INSERT INTO audit_logs (
                            workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                        )
                        VALUES ($1, NULL, 'consent.denied', 'agent', $2, $3, $4::jsonb)
                        """,
                        workspace_id,
                        str(agent_id),
                        ctx.correlation_id,
                        json.dumps({"consent_type": "visual_likeness", "job_type": self.job_type}),
                    )
                    raise PermissionError("Active visual_likeness consent required")

                src_key: str | None = None
                if media_asset_id is not None:
                    asset = await conn.fetchrow(
                        """
                        SELECT id, storage_key, status
                        FROM media_assets
                        WHERE workspace_id = $1 AND agent_id = $2 AND id = $3
                        """,
                        workspace_id,
                        agent_id,
                        media_asset_id,
                    )
                    if asset is None:
                        raise RuntimeError(f"Media asset {media_asset_id} not found")
                    if asset["status"] != "validated":
                        raise RuntimeError(
                            f"Media asset {media_asset_id} status is '{asset['status']}', expected 'validated'"
                        )
                    src_key = str(asset["storage_key"])

        with tempfile.TemporaryDirectory() as tmpdir:
            if src_key is not None:
                local_img = Path(tmpdir) / "portrait.png"
                await asyncio.to_thread(
                    self._clients.s3.download_file,
                    self._s3_bucket,
                    src_key,
                    str(local_img),
                )
            else:
                if not self._default_portrait_path.exists():
                    raise RuntimeError(
                        f"Default avatar portrait not found: {self._default_portrait_path}"
                    )
                local_img = self._default_portrait_path
            bgr = cv2.imread(str(local_img))
            if bgr is None:
                raise RuntimeError(f"Unable to decode portrait image from {src_key or local_img}")

            if mode == "vrm_3d":
                uv_res = await asyncio.to_thread(
                    self._uv_projector.process, bgr, Path(tmpdir) / "uv"
                )
                out_vrm = Path(tmpdir) / "avatar.vrm"
                await asyncio.to_thread(
                    self._vrm_builder.build,
                    uv_res.albedo_path,
                    uv_res.deltas_path,
                    out_vrm,
                )
                out_key = (
                    f"workspaces/{workspace_id}/agents/{agent_id}/avatar/"
                    f"vrm/{avatar_version_id}/avatar.vrm"
                )
                await asyncio.to_thread(
                    self._clients.s3.upload_file,
                    str(out_vrm),
                    self._s3_bucket,
                    out_key,
                )
                avatar_format = "vrm"
                audit_action = "avatar.vrm_ready"
            else:
                crop_res = await asyncio.to_thread(self._cropper.crop, bgr)
                cache = await asyncio.to_thread(
                    self._engine.extract_source_cache,
                    crop_res.rgb_256_nchw,
                    crop_res.m_c2o,
                    crop_res.crop_512_bgr,
                )
                npz_bytes = cache.to_npz_bytes()
                cache_path = Path(tmpdir) / "source_cache.npz"
                cache_path.write_bytes(npz_bytes)

                out_key = (
                    f"workspaces/{workspace_id}/agents/{agent_id}/avatar/"
                    f"liveportrait/{avatar_version_id}/source_cache.npz"
                )
                await asyncio.to_thread(
                    self._clients.s3.upload_file,
                    str(cache_path),
                    self._s3_bucket,
                    out_key,
                )
                avatar_format = "liveportrait_2d"
                audit_action = "avatar.liveportrait_ready"

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )
                await conn.execute(
                    """
                    INSERT INTO avatar_versions (
                        id, workspace_id, agent_id, storage_key, format, status
                    )
                    VALUES ($1, $2, $3, $4, $5, 'ready')
                    ON CONFLICT (id) DO UPDATE SET storage_key = EXCLUDED.storage_key, format = EXCLUDED.format, status = 'ready'
                    """,
                    avatar_version_id,
                    workspace_id,
                    agent_id,
                    out_key,
                    avatar_format,
                )
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, $2, 'avatar_version', $3, $4, $5::jsonb)
                    """,
                    workspace_id,
                    audit_action,
                    str(avatar_version_id),
                    ctx.correlation_id,
                    json.dumps({"storage_key": out_key, "media_asset_id": str(media_asset_id)}),
                )

        logger.info(audit_action, avatar_version_id=str(avatar_version_id), mode=mode)
        return {
            "status": "ready",
            "mode": mode,
            "avatar_version_id": str(avatar_version_id),
            "storage_key": out_key,
        }


AvatarReconstructStubHandler = AvatarReconstructHandler
