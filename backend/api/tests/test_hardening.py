from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import pytest

from app.core.config import Settings, get_settings
from app.main import create_app
from app.modules.memory.embeddings import (
    DeterministicHashEmbeddingProvider,
    OpenAIEmbeddingProvider,
    create_embedding_provider,
)


@pytest.mark.asyncio
async def test_cors_preflight_headers_present() -> None:
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.options(
            "/v1/workspaces",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-User-Id,X-Workspace-Id",
            },
        )
        assert res.status_code == 200
        assert res.headers.get("access-control-allow-origin") == "http://localhost:5173"


@pytest.mark.asyncio
async def test_jwt_auth_mode_and_production_dev_header_rejection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "test-jwt-secret-key-at-least-32-bytes"
    user_id = uuid4()
    token = jwt.encode({"sub": str(user_id)}, secret, algorithm="HS256")

    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("JWT_SECRET", secret)
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")
    get_settings.cache_clear()

    try:
        app = create_app()
        app.state.clients = SimpleNamespace(db_pool=None, redis=None, s3=None)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Missing bearer token -> 401 even if X-User-Id is sent
            no_auth = await client.get("/v1/workspaces", headers={"X-User-Id": str(user_id)})
            assert no_auth.status_code == 401

            # Invalid bearer token -> 401
            bad_auth = await client.get(
                "/v1/workspaces",
                headers={"Authorization": "Bearer invalid.token.value"},
            )
            assert bad_auth.status_code == 401

            # Valid bearer token passes auth dependency (503 only because lifespan pool isn't attached)
            valid_auth = await client.get(
                "/v1/workspaces",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert valid_auth.status_code != 401

        # Outside development, X-User-Id is rejected even when AUTH_MODE=dev_header
        monkeypatch.setenv("AUTH_MODE", "dev_header")
        monkeypatch.setenv("ENVIRONMENT", "production")
        get_settings.cache_clear()
        prod_app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=prod_app), base_url="http://test"
        ) as client:
            prod_res = await client.get("/v1/workspaces", headers={"X-User-Id": str(user_id)})
            assert prod_res.status_code == 401
    finally:
        get_settings.cache_clear()


def test_embedding_provider_selection() -> None:
    stub_provider = create_embedding_provider(Settings(LLM_PROVIDER="stub", LLM_API_KEY=""))
    assert isinstance(stub_provider, DeterministicHashEmbeddingProvider)

    live_provider = create_embedding_provider(
        Settings(LLM_PROVIDER="openai", LLM_API_KEY="sk-test-123")
    )
    assert isinstance(live_provider, OpenAIEmbeddingProvider)
