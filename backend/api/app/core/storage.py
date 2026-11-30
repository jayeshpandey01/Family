import asyncio
import re
from typing import Any
from uuid import UUID

import asyncpg
import boto3
from botocore.client import Config as BotoConfig

from app.core.config import Settings
from app.core.db import TenantContext
from app.core.repository import AuditLogRepository

_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def sanitize_filename(filename: str) -> str:
    """Validate and sanitize a filename, rejecting path traversal or unsafe characters."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise ValueError("Invalid filename: path traversal characters are forbidden")
    if filename.startswith(".") or not _SAFE_FILENAME_RE.match(filename):
        raise ValueError("Invalid filename: only alphanumeric, dot, underscore, and hyphen allowed")
    return filename


def build_media_storage_key(
    workspace_id: UUID,
    agent_id: UUID,
    asset_id: UUID,
    filename: str,
) -> str:
    """Construct a deterministic tenant-prefixed S3 object key."""
    safe_name = sanitize_filename(filename)
    return f"workspaces/{workspace_id}/agents/{agent_id}/media/{asset_id}/{safe_name}"


class S3StorageService:
    """Private S3/MinIO signed URL generator with mandatory audit logging."""

    def __init__(self, settings: Settings, s3_client: Any | None = None) -> None:
        self._bucket = settings.S3_BUCKET
        public_endpoint = settings.S3_PUBLIC_ENDPOINT or settings.S3_ENDPOINT
        if s3_client is not None and public_endpoint == settings.S3_ENDPOINT:
            self._presign_client = s3_client
        else:
            self._presign_client = boto3.client(
                "s3",
                endpoint_url=public_endpoint,
                aws_access_key_id=settings.S3_ACCESS_KEY,
                aws_secret_access_key=settings.S3_SECRET_KEY,
                region_name=settings.S3_REGION,
                config=BotoConfig(signature_version="s3v4"),
            )

    async def generate_presigned_put(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        storage_key: str,
        content_type: str,
        max_bytes: int,
        expires_in: int = 300,
    ) -> str:
        """Issue a short-lived presigned PUT URL and append an audit log entry."""
        if not storage_key.startswith(f"workspaces/{ctx.workspace_id}/"):
            raise ValueError("Storage key does not match active workspace")

        url = await asyncio.to_thread(
            self._presign_client.generate_presigned_url,
            ClientMethod="put_object",
            Params={
                "Bucket": self._bucket,
                "Key": storage_key,
                "ContentType": content_type,
            },
            ExpiresIn=expires_in,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="media.presigned_put_issued",
            resource_type="media_asset",
            resource_id=storage_key,
            metadata={"content_type": content_type, "max_bytes": max_bytes, "expires_in": expires_in},
        )
        return str(url)

    async def generate_presigned_get(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        storage_key: str,
        expires_in: int = 300,
    ) -> str:
        """Issue a short-lived presigned GET URL and append an audit log entry."""
        if not storage_key.startswith(f"workspaces/{ctx.workspace_id}/"):
            raise ValueError("Storage key does not match active workspace")

        url = await asyncio.to_thread(
            self._presign_client.generate_presigned_url,
            ClientMethod="get_object",
            Params={
                "Bucket": self._bucket,
                "Key": storage_key,
            },
            ExpiresIn=expires_in,
        )
        await AuditLogRepository().append(
            conn,
            ctx,
            action="media.presigned_get_issued",
            resource_type="media_asset",
            resource_id=storage_key,
            metadata={"expires_in": expires_in},
        )
        return str(url)
