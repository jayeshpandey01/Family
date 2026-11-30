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
from app.modules.agent.runtime import GroundedAgentRuntime, RuntimeChunk

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


class _MultiClauseLLM:
    async def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]:
        yield RuntimeChunk(text_delta="Hello there, I remember the sunny garden! ")
        yield RuntimeChunk(text_delta="We planted tomatoes together every spring.")


class _SlowClauseLLM:
    async def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]:
        yield RuntimeChunk(text_delta="First clause arrives immediately for playback. ")
        await asyncio.sleep(0.5)
        yield RuntimeChunk(text_delta="Second clause should be cancelled before finishing.")


@pytest.mark.asyncio
async def test_ws_binary_audio_stream_barge_in_and_consent_revocation(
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
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'VoiceStreamOwner')",
                owner,
                f"vs-{owner.hex[:8]}@example.com",
            )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Voice Stream WS", "slug": f"vsws-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws['id']}/agents",
                    json={"display_name": "Streaming Agent"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            consent_res = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={"consent_type": "voice_cloning", "status": "granted"},
                headers={"X-User-Id": str(owner)},
            )
            assert consent_res.status_code in (200, 201)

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
                    json={"agent_id": agent["id"], "title": "Voice stream test"},
                    headers={"X-User-Id": str(owner), "X-Workspace-Id": ws["id"]},
                )
            ).json()

        monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
        get_settings.cache_clear()

        ws_app = create_app()
        ws_app.state.agent_runtime = GroundedAgentRuntime(llm_provider=_MultiClauseLLM())

        binary_frames: list[bytes] = []
        json_events: list[dict[str, Any]] = []

        with TestClient(ws_app) as sync_client:
            with sync_client.websocket_connect(
                f"/v1/conversations/{conv['id']}/stream?user_id={owner}&workspace_id={ws['id']}"
            ) as websocket:
                websocket.send_json(
                    {
                        "type": "user.message",
                        "content": "Tell me about the garden",
                        "audio": {
                            "enabled": True,
                            "codec": "pcm",
                            "transport": "binary",
                            "language": "en",
                        },
                    }
                )
                while True:
                    msg = websocket.receive()
                    if msg.get("bytes") is not None:
                        binary_frames.append(msg["bytes"])
                    elif msg.get("text") is not None:
                        ev = json.loads(msg["text"])
                        json_events.append(ev)
                        if ev.get("event") == "turn.complete":
                            break

            assert len(binary_frames) > 0
            turn_ids: set[UUID] = set()
            seqs: list[int] = []
            for frame in binary_frames:
                assert len(frame) == 21 + 960
                frame_turn_id = UUID(bytes=frame[:16])
                seq_num, codec_id = struct.unpack(">IB", frame[16:21])
                turn_ids.add(frame_turn_id)
                seqs.append(seq_num)
                assert codec_id == CODEC_PCM_24K

            assert len(turn_ids) == 1
            turn_id = next(iter(turn_ids))
            assert seqs == list(range(len(binary_frames)))

            metrics_events = [e for e in json_events if e.get("event") == "voice.metrics"]
            assert len(metrics_events) == 1
            assert metrics_events[0]["codec"] == "pcm"
            assert metrics_events[0]["language"] == "en"
            assert metrics_events[0]["tts_first_chunk_ms"] >= 0
            assert metrics_events[0]["audio_duration_ms"] > 0

            # Report client-side playback metrics
            client_metrics_res = sync_client.post(
                "/v1/voice/metrics/client",
                json={
                    "agent_id": agent["id"],
                    "conversation_id": conv["id"],
                    "turn_id": str(turn_id),
                    "language": "en",
                    "client_ttfa_ms": 48.5,
                    "chunk_interarrival_p95_ms": 12.3,
                    "underrun_count": 0,
                },
                headers={"X-User-Id": str(owner), "X-Workspace-Id": ws["id"]},
            )
            assert client_metrics_res.status_code == 204

        # Verify persisted metrics row in Postgres under RLS
        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    ws["id"],
                )
                row = await conn.fetchrow(
                    """
                    SELECT tts_first_chunk_ms, client_ttfa_ms, chunk_interarrival_p95_ms, underrun_count
                    FROM voice_stream_metrics
                    WHERE turn_id = $1
                    """,
                    turn_id,
                )
                assert row is not None
                assert float(row["tts_first_chunk_ms"]) >= 0.0
                assert float(row["client_ttfa_ms"]) == pytest.approx(48.5)
                assert float(row["chunk_interarrival_p95_ms"]) == pytest.approx(12.3)
                assert row["underrun_count"] == 0

        # Test barge-in turn.cancel
        ws_barge_app = create_app()
        ws_barge_app.state.agent_runtime = GroundedAgentRuntime(llm_provider=_SlowClauseLLM())
        with TestClient(ws_barge_app) as sync_client:
            with sync_client.websocket_connect(
                f"/v1/conversations/{conv['id']}/stream?user_id={owner}&workspace_id={ws['id']}"
            ) as websocket:
                websocket.send_json(
                    {
                        "type": "user.message",
                        "content": "Start talking slowly",
                        "audio": {
                            "enabled": True,
                            "codec": "pcm",
                            "transport": "binary",
                            "language": "en",
                        },
                    }
                )
                # Wait for first text or audio chunk, then cancel
                first_msg = websocket.receive()
                assert first_msg.get("bytes") is not None or first_msg.get("text") is not None
                websocket.send_json({"type": "turn.cancel"})
                cancelled_seen = False
                for _ in range(100):
                    msg = websocket.receive()
                    if msg.get("text") is not None:
                        ev = json.loads(msg["text"])
                        if ev.get("event") == "turn.cancelled":
                            cancelled_seen = True
                            break
                assert cancelled_seen is True

        # Revoke voice_cloning consent and verify zero binary frames are emitted
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            revoke_res = await client.post(
                f"/v1/workspaces/{ws['id']}/agents/{agent['id']}/consents",
                json={"consent_type": "voice_cloning", "status": "revoked"},
                headers={"X-User-Id": str(owner)},
            )
            assert revoke_res.status_code in (200, 201)

        with TestClient(ws_app) as sync_client:
            with sync_client.websocket_connect(
                f"/v1/conversations/{conv['id']}/stream?user_id={owner}&workspace_id={ws['id']}"
            ) as websocket:
                websocket.send_json(
                    {
                        "type": "user.message",
                        "content": "Should not emit audio now",
                        "audio": {
                            "enabled": True,
                            "codec": "pcm",
                            "transport": "binary",
                            "language": "en",
                        },
                    }
                )
                revoked_binary: list[bytes] = []
                revoked_events: list[dict[str, Any]] = []
                while True:
                    msg = websocket.receive()
                    if msg.get("bytes") is not None:
                        revoked_binary.append(msg["bytes"])
                    elif msg.get("text") is not None:
                        ev = json.loads(msg["text"])
                        revoked_events.append(ev)
                        if ev.get("event") == "turn.complete":
                            break
                assert revoked_binary == []
                assert any(e.get("event") == "turn.complete" for e in revoked_events)
    finally:
        get_settings.cache_clear()
        await pool.close()
