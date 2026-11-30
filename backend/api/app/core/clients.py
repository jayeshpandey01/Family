import asyncio
from dataclasses import dataclass
from typing import Any

import asyncpg
import boto3
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class AppClients:
    """Container for shared backend infrastructure clients."""

    db_pool: asyncpg.Pool | None
    redis: aioredis.Redis
    s3: Any


async def create_clients(settings: Settings) -> AppClients:
    """Initialize PostgreSQL pool, Redis client, and S3/MinIO client."""
    db_pool: asyncpg.Pool | None = None
    try:
        db_pool = await asyncpg.create_pool(dsn=settings.DATABASE_URL, min_size=1, max_size=10)
    except Exception as exc:
        logger.warning("postgres_init_deferred", error=str(exc))

    redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)

    s3_client = boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        config=BotoConfig(signature_version="s3v4"),
    )

    if settings.S3_AUTO_CREATE_BUCKET:
        await asyncio.to_thread(_ensure_bucket_exists, s3_client, settings.S3_BUCKET)

    return AppClients(db_pool=db_pool, redis=redis_client, s3=s3_client)


def _ensure_bucket_exists(s3_client: Any, bucket: str) -> None:
    """Create the dev S3 bucket if it does not already exist."""
    try:
        s3_client.head_bucket(Bucket=bucket)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in {"404", "NoSuchBucket", "NotFound"}:
            s3_client.create_bucket(Bucket=bucket)
            logger.info("s3_bucket_created", bucket=bucket)
        else:
            logger.warning("s3_bucket_check_failed", bucket=bucket, error=str(exc))
    except Exception as exc:
        logger.warning("s3_init_deferred", bucket=bucket, error=str(exc))


async def close_clients(clients: AppClients) -> None:
    """Gracefully close infrastructure client connections."""
    if clients.db_pool is not None:
        await clients.db_pool.close()
    await clients.redis.aclose()
