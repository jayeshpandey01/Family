import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
import structlog
from redis.exceptions import ResponseError

from worker.core.logging import get_logger
from worker.workflows.interfaces import JobHandler

logger = get_logger(__name__)


@dataclass
class RedisJobContext:
    """Redis-backed implementation of JobContext."""

    job_id: str
    correlation_id: str
    attempt: int
    redis: aioredis.Redis

    async def heartbeat(self, details: dict[str, Any] | None = None) -> None:
        mapping: dict[str, str] = {
            "last_heartbeat_at": datetime.now(UTC).isoformat(),
        }
        if details is not None:
            mapping["heartbeat_details"] = json.dumps(details)
        await self.redis.hset(f"paw:job_status:{self.job_id}", mapping=mapping)


class RedisJobEnqueuer:
    """Redis Streams implementation of JobEnqueuer."""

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
                return existing

        job_id = str(uuid.uuid4())
        corr_id = correlation_id or str(uuid.uuid4())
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


class RedisStreamWorker:
    """Redis Streams consumer-group worker dispatching to JobHandler instances."""

    def __init__(
        self,
        redis: aioredis.Redis,
        stream_key: str,
        consumer_group: str,
        consumer_name: str,
    ) -> None:
        self._redis = redis
        self._stream_key = stream_key
        self._consumer_group = consumer_group
        self._consumer_name = consumer_name
        self._handlers: dict[str, JobHandler] = {}
        self._stop_event = asyncio.Event()

    def register(self, handler: JobHandler) -> None:
        """Register a JobHandler by its job_type."""
        self._handlers[handler.job_type] = handler

    async def ensure_group(self) -> None:
        """Create the consumer group if it does not already exist."""
        try:
            await self._redis.xgroup_create(
                name=self._stream_key,
                groupname=self._consumer_group,
                id="0",
                mkstream=True,
            )
            logger.info(
                "consumer_group_created",
                stream=self._stream_key,
                group=self._consumer_group,
            )
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    def request_stop(self) -> None:
        """Signal the consumer loop to stop gracefully."""
        self._stop_event.set()

    async def process_message(self, message_id: str, fields: dict[str, str]) -> None:
        """Parse and execute a single Redis Stream entry."""
        raw = fields.get("data")
        if not raw:
            await self._redis.xack(self._stream_key, self._consumer_group, message_id)
            return

        envelope = json.loads(raw)
        job_id = envelope["job_id"]
        job_type = envelope["job_type"]
        correlation_id = envelope.get("correlation_id", "")
        payload = envelope.get("payload", {})

        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(correlation_id=correlation_id, job_id=job_id)

        handler = self._handlers.get(job_type)
        if handler is None:
            logger.error("unknown_job_type", job_type=job_type)
            await self._redis.hset(
                f"paw:job_status:{job_id}",
                mapping={"status": "failed", "error": f"Unknown job_type: {job_type}"},
            )
            await self._redis.xack(self._stream_key, self._consumer_group, message_id)
            return

        ctx = RedisJobContext(
            job_id=job_id,
            correlation_id=correlation_id,
            attempt=1,
            redis=self._redis,
        )

        try:
            await self._redis.hset(
                f"paw:job_status:{job_id}",
                mapping={"status": "running", "started_at": datetime.now(UTC).isoformat()},
            )
            result = await handler.handle(ctx, payload)
            await self._redis.hset(
                f"paw:job_status:{job_id}",
                mapping={
                    "status": "completed",
                    "completed_at": datetime.now(UTC).isoformat(),
                    "result": json.dumps(result),
                },
            )
            await self._redis.xack(self._stream_key, self._consumer_group, message_id)
            logger.info("job_completed", job_type=job_type)
        except Exception as exc:
            logger.exception("job_failed", job_type=job_type, error=str(exc))
            await self._redis.hset(
                f"paw:job_status:{job_id}",
                mapping={"status": "failed", "error": str(exc)},
            )
            await self._redis.xack(self._stream_key, self._consumer_group, message_id)
        finally:
            structlog.contextvars.clear_contextvars()

    async def run(self) -> None:
        """Run the consumer loop until stop is requested."""
        await self.ensure_group()
        logger.info(
            "worker_listening",
            stream=self._stream_key,
            group=self._consumer_group,
            consumer=self._consumer_name,
        )

        while not self._stop_event.is_set():
            try:
                entries = await self._redis.xreadgroup(
                    groupname=self._consumer_group,
                    consumername=self._consumer_name,
                    streams={self._stream_key: ">"},
                    count=10,
                    block=2000,
                )
                for _stream_name, messages in entries:
                    for message_id, fields in messages:
                        await self.process_message(message_id, fields)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.error("worker_poll_error", error=str(exc))
                await asyncio.sleep(1.0)
