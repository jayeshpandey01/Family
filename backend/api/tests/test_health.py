from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.main import create_app


class _FakeConn:
    def __init__(self, has_vector: bool = True) -> None:
        self._has_vector = has_vector

    async def fetchval(self, query: str):
        if "pg_extension" in query:
            return self._has_vector
        return 1


class _FakeAcquire:
    def __init__(self, conn: _FakeConn) -> None:
        self._conn = conn

    async def __aenter__(self) -> _FakeConn:
        return self._conn

    async def __aexit__(self, *args) -> None:
        return None


class _FakePool:
    def __init__(self, has_vector: bool = True) -> None:
        self._conn = _FakeConn(has_vector=has_vector)

    def acquire(self) -> _FakeAcquire:
        return _FakeAcquire(self._conn)


@pytest.mark.asyncio
async def test_health_live_and_correlation_id() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health/live", headers={"X-Request-ID": "corr-123"})

    assert resp.status_code == 200
    assert resp.json() == {"status": "alive"}
    assert resp.headers["X-Request-ID"] == "corr-123"


@pytest.mark.asyncio
async def test_health_ready_all_healthy() -> None:
    app = create_app()
    redis_mock = AsyncMock()
    redis_mock.ping = AsyncMock(return_value=True)
    s3_mock = MagicMock()
    s3_mock.head_bucket = MagicMock(return_value={})

    app.state.clients = SimpleNamespace(
        db_pool=_FakePool(has_vector=True),
        redis=redis_mock,
        s3=s3_mock,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health/ready")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["dependencies"]["postgres"]["status"] == "healthy"
    assert body["dependencies"]["redis"]["status"] == "healthy"
    assert body["dependencies"]["minio"]["status"] == "healthy"


@pytest.mark.asyncio
async def test_health_ready_returns_503_when_pgvector_missing() -> None:
    app = create_app()
    redis_mock = AsyncMock()
    redis_mock.ping = AsyncMock(return_value=True)
    s3_mock = MagicMock()
    s3_mock.head_bucket = MagicMock(return_value={})

    app.state.clients = SimpleNamespace(
        db_pool=_FakePool(has_vector=False),
        redis=redis_mock,
        s3=s3_mock,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/health/ready")

    assert resp.status_code == 503
    body = resp.json()
    assert body["status"] == "degraded"
    assert body["dependencies"]["postgres"]["status"] == "unhealthy"
