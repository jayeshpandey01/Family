import json
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import redis.asyncio as aioredis


class RedisStreamEnqueuer:
    """API-side job enqueuer matching backend/worker RedisStreamWorker envelope."""

    def __init__(self, redis: aioredis.Redis, stream_key: str = "paw:jobs") -> None:
        self._redis = redis
        self._stream_key = stream_key

    async def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> str:
        if idempotency_key:
            existing = await self._redis.get(f"paw:idempotency:{idempotency_key}")
            if existing:
                return str(existing)

        job_id = str(uuid4())
        corr_id = correlation_id or str(uuid4())
        envelope = {
            "job_id": job_id,
            "job_type": job_type,
            "payload": payload,
            "correlation_id": corr_id,
            "idempotency_key": idempotency_key,
            "enqueued_at": datetime.now(UTC).isoformat(),
        }

        await self._redis.xadd(self._stream_key, {"data": json.dumps(envelope)})
        await self._redis.hset(
            f"paw:job_status:{job_id}",
            mapping={
                "status": "queued",
                "job_type": job_type,
                "correlation_id": corr_id,
            },
        )
        if idempotency_key:
            await self._redis.set(f"paw:idempotency:{idempotency_key}", job_id, ex=86400)
        return job_id
