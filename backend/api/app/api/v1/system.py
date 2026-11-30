import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.logging import get_logger

router = APIRouter(prefix="/system", tags=["system"])
logger = get_logger(__name__)


class PingJobRequest(BaseModel):
    message: str = Field(default="ping", max_length=256)
    idempotency_key: str | None = Field(default=None, max_length=128)


class PingJobResponse(BaseModel):
    job_id: str
    correlation_id: str
    status: str = "queued"


@router.post("/ping-job", response_model=PingJobResponse, status_code=status.HTTP_202_ACCEPTED)
async def enqueue_ping_job(request: Request, body: PingJobRequest | None = None) -> PingJobResponse:
    """Dev-only endpoint that enqueues a `system.ping` job onto Redis Streams."""
    settings = get_settings()
    if settings.ENVIRONMENT == "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="system.ping endpoint is disabled in production",
        )

    payload = body or PingJobRequest()
    job_id = str(uuid.uuid4())
    correlation_id = getattr(request.state, "correlation_id", str(uuid.uuid4()))

    envelope = {
        "job_id": job_id,
        "job_type": "system.ping",
        "payload": {"message": payload.message},
        "correlation_id": correlation_id,
        "idempotency_key": payload.idempotency_key,
        "enqueued_at": datetime.now(UTC).isoformat(),
    }

    redis_client = request.app.state.clients.redis
    await redis_client.xadd(settings.JOB_STREAM_KEY, {"data": json.dumps(envelope)})
    await redis_client.hset(
        f"paw:job_status:{job_id}",
        mapping={
            "status": "queued",
            "job_type": "system.ping",
            "correlation_id": correlation_id,
        },
    )

    logger.info("ping_job_enqueued", job_id=job_id, stream=settings.JOB_STREAM_KEY)
    return PingJobResponse(job_id=job_id, correlation_id=correlation_id, status="queued")
