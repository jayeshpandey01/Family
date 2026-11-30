import asyncio
import json
import os
import struct
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.migrations import apply_migrations
from app.main import create_app
from app.modules.agent.audio_stream import CODEC_PCM_24K
from app.modules.agent.portrait_stream import CODEC_WEBP_512
from app.modules.agent.runtime import GroundedAgentRuntime, RuntimeChunk

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


class _SlowPortraitLLM:
    async def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]:
        yield RuntimeChunk(text_delta="Hello! Look at the sunny photo on the wall. ")
        await asyncio.sleep(0.3)
        yield RuntimeChunk(text_delta="We took it last summer.")


@pytest.mark.asyncio
async def test_ws_fallback_2d_streams_audio_and_webp_video_and_cancels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    await apply_migrations(pool)
    app = create_app()
    app.state.clients = SimpleNamespace(db_pool=pool, redis=None, s3=MagicMock())

    owner = uuid4()
    profile_id = uuid4()

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'Fallback2DOwner')",
                owner,
                f"fb2d-{owner.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "FB2D WS", "slug": f"fb2d-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "Portrait Agent"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            for ctype in ("voice_cloning", "visual_likeness"):
                res = await client.post(
                    f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                    json={"consent_type": ctype, "status": "granted"},
                    headers={"X-User-Id": str(owner)},
                )
                assert res.status_code in (200, 201)

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)",
                        ws["id"],
                    )
                    await conn.execute(
                        """
                        INSERT INTO voice_profiles (
                            id, workspace_id, agent_id, storage_key, status,
                            provider, language, sample_rate_hz
                        )
                        VALUES ($1, $2, $3, $4, 'ready', 'stub', 'en', 24000)
                        """,
                        profile_id,
                        UUID(ws["id"]),
                        UUID(agent["id"]),
                        f"workspaces/{ws['id']}/agents/{agent['id']}/voice/ref.wav",
                    )

            conv = (
                await client.post(
                    "/v1/conversations",
                    json={"agent_id": agent["id"], "title": "Fallback 2D stream"},
                    headers={"X-User-Id": str(owner), "X-Workspace-Id": ws["id"]},
                )
            ).json()

        monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
        get_settings.cache_clear()

        ws_app = create_app()
        ws_app.state.agent_runtime = GroundedAgentRuntime(llm_provider=_SlowPortraitLLM())

        audio_frames: list[bytes] = []
        video_pts: list[int] = []

        with TestClient(ws_app) as sync_client:
            with sync_client.websocket_connect(
                f"/v1/conversations/{conv['id']}/stream?user_id={owner}&workspace_id={ws['id']}"
            ) as websocket:
                websocket.send_json(
                    {
                        "type": "user.message",
                        "content": "Tell me about the summer photo",
                        "audio": {
                            "enabled": True,
                            "codec": "pcm",
                            "transport": "binary",
                            "language": "en",
                        },
                        "video": {
                            "enabled": True,
                            "mode": "fallback_2d",
                            "fps": 24,
                            "codec": "webp",
                        },
                    }
                )
                while True:
                    msg = websocket.receive()
                    if msg.get("bytes") is not None:
                        frame = msg["bytes"]
                        _, codec_id = struct.unpack(">IB", frame[16:21])
                        if codec_id == CODEC_PCM_24K:
                            audio_frames.append(frame)
                        elif codec_id == CODEC_WEBP_512:
                            assert len(frame) > 25
                            (pts_ms,) = struct.unpack(">I", frame[21:25])
                            video_pts.append(pts_ms)
                    elif msg.get("text") is not None:
                        ev = json.loads(msg["text"])
                        if ev.get("event") == "turn.complete":
                            break

                assert len(audio_frames) > 0
                assert len(video_pts) > 0
                assert video_pts == sorted(video_pts)

                # Test barge-in turn.cancel halts both audio & video
                websocket.send_json(
                    {
                        "type": "user.message",
                        "content": "Cancel me",
                        "audio": {"enabled": True, "codec": "pcm", "transport": "binary"},
                        "video": {"enabled": True, "mode": "fallback_2d", "fps": 24, "codec": "webp"},
                    }
                )
                first = websocket.receive()
                assert first.get("bytes") is not None or first.get("text") is not None
                websocket.send_json({"type": "turn.cancel"})
                cancelled = False
                for _ in range(100):
                    msg = websocket.receive()
                    if msg.get("text") is not None:
                        ev = json.loads(msg["text"])
                        if ev.get("event") == "turn.cancelled":
                            cancelled = True
                            break
                assert cancelled is True
    finally:
        get_settings.cache_clear()
        await pool.close()
