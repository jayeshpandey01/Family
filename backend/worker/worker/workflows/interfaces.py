from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class JobContext(Protocol):
    """Execution context passed to job handlers; mirrors Temporal activity context."""

    job_id: str
    correlation_id: str
    attempt: int

    async def heartbeat(self, details: dict[str, Any] | None = None) -> None:
        """Report liveness and optional progress details for long-running jobs."""
        ...


@runtime_checkable
class JobEnqueuer(Protocol):
    """Queue-agnostic interface for enqueuing background jobs."""

    async def enqueue(
        self,
        job_type: str,
        payload: dict[str, Any],
        idempotency_key: str | None = None,
        correlation_id: str | None = None,
    ) -> str:
        """Enqueue a job and return its unique job_id."""
        ...


@runtime_checkable
class JobHandler(Protocol):
    """Queue-agnostic handler interface; swap Redis runner for Temporal without changing handlers."""

    job_type: str

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute the job and return a JSON-serializable result."""
        ...
