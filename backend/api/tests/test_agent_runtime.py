import os
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.core.migrations import apply_migrations
from app.main import create_app
from app.modules.agent.actions import validate_and_filter_actions
from app.modules.agent.runtime import GroundedAgentRuntime, RuntimeChunk
from app.modules.memory.repository import compute_deterministic_embedding

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


def test_allowlisted_action_validator_filters_unsafe_actions() -> None:
    accepted, rejected = validate_and_filter_actions(
        [
            {"action_type": "expression", "mood": "happy", "intensity": 0.8, "duration_ms": 1200},
            {"action_type": "look_at", "target": "camera"},
            {"action_type": "animation", "clip": "nod", "loop": False},
            {"action_type": "focus_object", "object_id": "photo_frame_1"},
            {"action_type": "execute_shell", "cmd": "rm -rf /"},
            {"action_type": "expression", "mood": "happy", "intensity": 2.5, "duration_ms": 500},
        ]
    )
    assert len(accepted) == 4
    assert len(rejected) == 2
    assert rejected[0].action_type == "execute_shell"
    assert rejected[1].action_type == "expression"


@pytest.mark.asyncio
async def test_grounded_runtime_citations_unknown_ack_actions_and_ws_isolation(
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
    public_user = uuid4()
    ws_b_user = uuid4()

    try:
        async with pool.acquire() as conn:
            for uid, name in [
                (owner, "ConvOwner"),
                (public_user, "ConvPublic"),
                (ws_b_user, "ConvWSB"),
            ]:
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, $3)",
                    uid,
                    f"{name.lower()}-{uid.hex[:8]}@example.com",
                    name,
                )

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ws_a = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Agent WS A", "slug": f"ag-a-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            ws_b = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "Agent WS B", "slug": f"ag-b-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(ws_b_user)},
                )
            ).json()
            agent = (
                await client.post(
                    f"/v1/workspaces/{ws_a['id']}/agents",
                    json={"display_name": "Asha", "persona_summary": "Warm family companion"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()

            ws_a_uuid = UUID(ws_a["id"])
            ag_uuid = UUID(agent["id"])
            asset_id = uuid4()
            seg_id = uuid4()

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_a["id"]
                    )
                    await conn.execute(
                        "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'member')",
                        ws_a_uuid,
                        public_user,
                    )
                    await conn.execute(
                        """
                        INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                        VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 100, 'validated')
                        """,
                        asset_id,
                        ws_a_uuid,
                        ag_uuid,
                        owner,
                        f"workspaces/{ws_a_uuid}/agents/{ag_uuid}/media/{asset_id}/a.wav",
                    )
                    await conn.execute(
                        """
                        INSERT INTO transcript_segments (id, workspace_id, agent_id, media_asset_id, start_ms, end_ms, text)
                        VALUES ($1, $2, $3, $4, 200, 1400, 'Favorite tea is masala chai')
                        """,
                        seg_id,
                        ws_a_uuid,
                        ag_uuid,
                        asset_id,
                    )
                    # Seed a full-only memory about masala chai and a public memory about gardening
                    for content, vis in [
                        ("Private favorite tea is masala chai", "full"),
                        ("Public hobby is balcony gardening", "public_only"),
                    ]:
                        mid = await conn.fetchval(
                            """
                            INSERT INTO memories (workspace_id, agent_id, memory_type, content, visibility_tier, verification_status)
                            VALUES ($1, $2, 'semantic', $3, $4, 'verified')
                            RETURNING id
                            """,
                            ws_a_uuid,
                            ag_uuid,
                            content,
                            vis,
                        )
                        await conn.execute(
                            """
                            INSERT INTO memory_sources (workspace_id, agent_id, memory_id, media_asset_id, transcript_segment_id, source_start_ms, source_end_ms, quote)
                            VALUES ($1, $2, $3, $4, $5, 200, 1400, $6)
                            """,
                            ws_a_uuid,
                            ag_uuid,
                            mid,
                            asset_id,
                            seg_id,
                            content,
                        )
                        vec = "[" + ",".join(str(x) for x in compute_deterministic_embedding(content)) + "]"
                        await conn.execute(
                            "INSERT INTO memory_embeddings (workspace_id, agent_id, memory_id, embedding) VALUES ($1, $2, $3, $4::vector)",
                            ws_a_uuid,
                            ag_uuid,
                            mid,
                            vec,
                        )

            await client.put(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent['id']}/relationships",
                json={"user_id": str(public_user), "relationship_type": "guest", "permission_tier": "public_only"},
                headers={"X-User-Id": str(owner)},
            )

            # Owner conversation: asks about masala chai -> grounded citation
            conv_owner = (
                await client.post(
                    "/v1/conversations",
                    json={"agent_id": agent["id"], "title": "Owner chat"},
                    headers={"X-User-Id": str(owner), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            turn1 = (
                await client.post(
                    f"/v1/conversations/{conv_owner['id']}/messages",
                    json={"content": "What is my favorite masala chai?"},
                    headers={"X-User-Id": str(owner), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert turn1["unknown_acknowledged"] is False
            assert len(turn1["citations"]) >= 1
            assert turn1["citations"][0]["media_asset_id"] == str(asset_id)

            # Public user conversation: asks about masala chai (full-only) -> unknown_acknowledged == True, zero leak
            conv_pub = (
                await client.post(
                    "/v1/conversations",
                    json={"agent_id": agent["id"], "title": "Public chat"},
                    headers={"X-User-Id": str(public_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            turn2 = (
                await client.post(
                    f"/v1/conversations/{conv_pub['id']}/messages",
                    json={"content": "What is the favorite masala chai?"},
                    headers={"X-User-Id": str(public_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert turn2["unknown_acknowledged"] is True
            assert turn2["citations"] == []
            assert "masala chai" not in turn2["content"].lower()

            # WebSocket streaming + unsafe action rejection test (use fresh app lifespan on TestClient's loop)
            class _MixedActionLLM:
                async def stream_turn(
                    self,
                    system_prompt: str,
                    history: list[dict[str, Any]],
                    retrieved_memories: list[dict[str, Any]],
                    user_message: str,
                ) -> AsyncIterator[RuntimeChunk]:
                    yield RuntimeChunk(text_delta="Hello ")
                    yield RuntimeChunk(
                        text_delta="from gardening!",
                        raw_actions=[
                            {"action_type": "animation", "clip": "wave", "loop": False},
                            {"action_type": "execute_shell", "cmd": "whoami"},
                        ],
                    )

            monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
            from app.core.config import get_settings

            get_settings.cache_clear()
            ws_app = create_app()
            ws_app.state.agent_runtime = GroundedAgentRuntime(llm_provider=_MixedActionLLM())
            with TestClient(ws_app) as sync_client:
                with sync_client.websocket_connect(
                    f"/v1/conversations/{conv_pub['id']}/stream?user_id={public_user}&workspace_id={ws_a['id']}"
                ) as ws:
                    ws.send_json({"type": "user.message", "content": "Tell me about gardening"})
                    events = []
                    while True:
                        ev = ws.receive_json()
                        events.append(ev)
                        if ev["event"] == "turn.complete":
                            break

                    ev_types = [e["event"] for e in events]
                    assert "agent.text_chunk" in ev_types
                    assert "agent.action" in ev_types
                    assert "turn.complete" in ev_types
                    streamed_actions = [e["action"] for e in events if e["event"] == "agent.action"]
                    assert len(streamed_actions) == 1
                    assert streamed_actions[0]["action_type"] == "animation"

                # Cross-tenant WebSocket rejection (Workspace B user -> close 1008)
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    with sync_client.websocket_connect(
                        f"/v1/conversations/{conv_owner['id']}/stream?user_id={ws_b_user}&workspace_id={ws_b['id']}"
                    ):
                        pass
                assert exc_info.value.code == 1008

            # Verify rejected action persisted in action_events & audit_logs
            hist = (
                await client.get(
                    f"/v1/conversations/{conv_pub['id']}/messages",
                    headers={"X-User-Id": str(public_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            statuses = {a["action_type"]: a["validation_status"] for a in hist["action_events"]}
            assert statuses["animation"] == "accepted"
            assert statuses["execute_shell"] == "rejected"
    finally:
        from app.core.config import get_settings

        get_settings.cache_clear()
        await pool.close()
