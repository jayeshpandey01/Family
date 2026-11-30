import json
from unittest.mock import AsyncMock

import pytest

from worker.jobs.ping import SystemPingHandler
from worker.workflows.interfaces import JobContext, JobEnqueuer, JobHandler
from worker.workflows.redis_queue import RedisJobContext, RedisJobEnqueuer, RedisStreamWorker


@pytest.mark.asyncio
async def test_system_ping_handler_records_heartbeat_and_returns_pong() -> None:
    redis_mock = AsyncMock()
    ctx = RedisJobContext(
        job_id="job-1",
        correlation_id="corr-1",
        attempt=1,
        redis=redis_mock,
    )
    handler = SystemPingHandler()

    assert isinstance(ctx, JobContext)
    assert isinstance(handler, JobHandler)

    result = await handler.handle(ctx, {"message": "hello"})
    assert result["pong"] == "hello"
    assert result["job_id"] == "job-1"
    assert result["correlation_id"] == "corr-1"
    redis_mock.hset.assert_awaited_once()


@pytest.mark.asyncio
async def test_redis_enqueuer_and_worker_process_message() -> None:
    redis_mock = AsyncMock()
    redis_mock.get = AsyncMock(return_value=None)
    redis_mock.xadd = AsyncMock(return_value="1-0")
    redis_mock.hset = AsyncMock(return_value=1)
    redis_mock.xack = AsyncMock(return_value=1)

    enqueuer = RedisJobEnqueuer(redis=redis_mock, stream_key="paw:jobs")
    assert isinstance(enqueuer, JobEnqueuer)

    job_id = await enqueuer.enqueue("system.ping", {"message": "test"}, correlation_id="corr-xyz")
    assert job_id

    stream_worker = RedisStreamWorker(
        redis=redis_mock,
        stream_key="paw:jobs",
        consumer_group="paw-workers",
        consumer_name="worker-test",
    )
    stream_worker.register(SystemPingHandler())

    envelope = {
        "job_id": job_id,
        "job_type": "system.ping",
        "payload": {"message": "test"},
        "correlation_id": "corr-xyz",
    }
    await stream_worker.process_message("1-0", {"data": json.dumps(envelope)})

    redis_mock.xack.assert_awaited_once_with("paw:jobs", "paw-workers", "1-0")
