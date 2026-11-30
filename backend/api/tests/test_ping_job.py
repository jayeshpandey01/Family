from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.main import create_app


@pytest.mark.asyncio
async def test_enqueue_ping_job_writes_stream_and_returns_202() -> None:
    app = create_app()
    redis_mock = AsyncMock()
    redis_mock.xadd = AsyncMock(return_value="1-0")
    redis_mock.hset = AsyncMock(return_value=1)

    app.state.clients = SimpleNamespace(
        db_pool=None,
        redis=redis_mock,
        s3=MagicMock(),
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/v1/system/ping-job",
            json={"message": "hello-worker"},
            headers={"X-Request-ID": "trace-abc"},
        )

    assert resp.status_code == 202
    body = resp.json()
    assert body["status"] == "queued"
    assert body["correlation_id"] == "trace-abc"
    assert body["job_id"]
    redis_mock.xadd.assert_awaited_once()
    redis_mock.hset.assert_awaited_once()
