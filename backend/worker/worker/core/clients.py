from dataclasses import dataclass
from typing import Any

import asyncpg
import boto3
import redis.asyncio as aioredis
from botocore.client import Config as BotoConfig

from worker.core.config import WorkerSettings
from worker.core.logging import get_logger

logger = get_logger(__name__)


@dataclass
class WorkerClients:
    """Container for worker infrastructure clients."""

    db_pool: asyncpg.Pool | None
    redis: aioredis.Redis
    s3: Any


async def create_worker_clients(settings: WorkerSettings) -> WorkerClients:
    """Create PostgreSQL pool, Redis, and S3/MinIO clients for the worker."""
    db_pool: asyncpg.Pool | None = None
    try:
        db_pool = await asyncpg.create_pool(dsn=settings.DATABASE_URL, min_size=1, max_size=5)
    except Exception as exc:
        logger.warning("worker_postgres_init_deferred", error=str(exc))

    redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    s3_client = boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT,
        aws_access_key_id=settings.S3_ACCESS_KEY,
        aws_secret_access_key=settings.S3_SECRET_KEY,
        region_name=settings.S3_REGION,
        config=BotoConfig(signature_version="s3v4"),
    )
    return WorkerClients(db_pool=db_pool, redis=redis_client, s3=s3_client)


async def close_worker_clients(clients: WorkerClients) -> None:
    """Close worker infrastructure connections."""
    if clients.db_pool is not None:
        await clients.db_pool.close()
    await clients.redis.aclose()
