from datetime import UTC, datetime
from typing import Any

from worker.core.logging import get_logger
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)


class SystemPingHandler:
    """Sample verification job that logs correlation_id and records completion."""

    job_type = "system.ping"

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        message = payload.get("message", "ping")
        logger.info(
            "system_ping_executed",
            job_id=ctx.job_id,
            correlation_id=ctx.correlation_id,
            attempt=ctx.attempt,
            message=message,
        )
        await ctx.heartbeat({"stage": "pong"})
        return {
            "pong": message,
            "job_id": ctx.job_id,
            "correlation_id": ctx.correlation_id,
            "processed_at": datetime.now(UTC).isoformat(),
        }
