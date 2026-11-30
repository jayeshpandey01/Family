import asyncio
import time
from typing import Any

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.core.config import get_settings
from app.core.logging import get_logger

router = APIRouter(prefix="/health", tags=["health"])
logger = get_logger(__name__)


class DependencyHealth(BaseModel):
    status: str
    latency_ms: float
    detail: str | None = None


class ReadinessResponse(BaseModel):
    status: str
    dependencies: dict[str, DependencyHealth]


@router.get("/live", status_code=status.HTTP_200_OK)
async def health_live() -> dict[str, str]:
    """Liveness probe indicating the API process is running."""
    return {"status": "alive"}


async def _check_postgres(request: Request) -> DependencyHealth:
    start = time.perf_counter()
    pool = getattr(request.app.state.clients, "db_pool", None)
    if pool is None:
        return DependencyHealth(
            status="unhealthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail="PostgreSQL connection pool not initialized",
        )
    try:
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
            has_vector = await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector')"
            )
            if not has_vector:
                return DependencyHealth(
                    status="unhealthy",
                    latency_ms=round((time.perf_counter() - start) * 1000, 2),
                    detail="pgvector extension is not installed",
                )
        return DependencyHealth(
            status="healthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail="pgvector enabled",
        )
    except Exception as exc:
        return DependencyHealth(
            status="unhealthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail=str(exc),
        )


async def _check_redis(request: Request) -> DependencyHealth:
    start = time.perf_counter()
    redis_client = request.app.state.clients.redis
    try:
        pong = await redis_client.ping()
        if not pong:
            raise RuntimeError("Redis PING returned falsy")
        return DependencyHealth(
            status="healthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )
    except Exception as exc:
        return DependencyHealth(
            status="unhealthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail=str(exc),
        )


async def _check_minio(request: Request) -> DependencyHealth:
    start = time.perf_counter()
    settings = get_settings()
    s3_client: Any = request.app.state.clients.s3
    try:
        await asyncio.to_thread(s3_client.head_bucket, Bucket=settings.S3_BUCKET)
        return DependencyHealth(
            status="healthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail=f"bucket={settings.S3_BUCKET}",
        )
    except Exception as exc:
        return DependencyHealth(
            status="unhealthy",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
            detail=str(exc),
        )


@router.get("/ready", response_model=ReadinessResponse)
async def health_ready(request: Request) -> JSONResponse:
    """Readiness probe verifying PostgreSQL (with pgvector), Redis, and MinIO/S3."""
    pg_health, redis_health, minio_health = await asyncio.gather(
        _check_postgres(request),
        _check_redis(request),
        _check_minio(request),
    )

    dependencies = {
        "postgres": pg_health,
        "redis": redis_health,
        "minio": minio_health,
    }
    all_healthy = all(dep.status == "healthy" for dep in dependencies.values())

    payload = ReadinessResponse(
        status="ready" if all_healthy else "degraded",
        dependencies=dependencies,
    )

    if not all_healthy:
        logger.warning(
            "readiness_check_failed",
            dependencies={k: v.model_dump() for k, v in dependencies.items()},
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )

    return JSONResponse(status_code=status.HTTP_200_OK, content=payload.model_dump())
