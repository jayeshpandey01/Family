import os
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import asyncpg
import httpx
import pytest

from app.core.migrations import apply_migrations
from app.main import create_app
from app.modules.memory.repository import compute_deterministic_embedding

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


async def _seed_memory(
    conn: asyncpg.Connection,
    ws_id: UUID,
    agent_id: UUID,
    asset_id: UUID,
    seg_id: UUID,
    content: str,
    visibility_tier: str,
    verification_status: str = "verified",
) -> UUID:
    mem_id = await conn.fetchval(
        """
        INSERT INTO memories (
            workspace_id, agent_id, memory_type, content, visibility_tier, verification_status, confidence
        )
        VALUES ($1, $2, 'semantic', $3, $4, $5, 0.9)
        RETURNING id
        """,
        ws_id,
        agent_id,
        content,
        visibility_tier,
        verification_status,
    )
    await conn.execute(
        """
        INSERT INTO memory_sources (
            workspace_id, agent_id, memory_id, media_asset_id, transcript_segment_id,
            source_start_ms, source_end_ms, quote
        )
        VALUES ($1, $2, $3, $4, $5, 100, 900, $6)
        """,
        ws_id,
        agent_id,
        mem_id,
        asset_id,
        seg_id,
        content,
    )
    vec = compute_deterministic_embedding(content)
    vec_literal = "[" + ",".join(str(x) for x in vec) + "]"
    await conn.execute(
        """
        INSERT INTO memory_embeddings (workspace_id, agent_id, memory_id, embedding)
        VALUES ($1, $2, $3, $4::vector)
        """,
        ws_id,
        agent_id,
        mem_id,
        vec_literal,
    )
    return mem_id


@pytest.mark.asyncio
async def test_hybrid_search_permission_tiers_provenance_and_isolation() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    await apply_migrations(pool)
    app = create_app()
    app.state.clients = SimpleNamespace(db_pool=pool, redis=None, s3=MagicMock())

    owner = uuid4()
    limited_user = uuid4()
    public_user = uuid4()
    stranger_member = uuid4()
    ws_b_user = uuid4()

    try:
        async with pool.acquire() as conn:
            for uid, name in [
                (owner, "Owner"),
                (limited_user, "Limited"),
                (public_user, "Public"),
                (stranger_member, "Stranger"),
                (ws_b_user, "WSB"),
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
                    json={"name": "RAG WS A", "slug": f"rag-a-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()
            ws_b = (
                await client.post(
                    "/v1/workspaces",
                    json={"name": "RAG WS B", "slug": f"rag-b-{uuid4().hex[:8]}"},
                    headers={"X-User-Id": str(ws_b_user)},
                )
            ).json()
            agent_a = (
                await client.post(
                    f"/v1/workspaces/{ws_a['id']}/agents",
                    json={"display_name": "RAG Agent"},
                    headers={"X-User-Id": str(owner)},
                )
            ).json()

            # Add workspace memberships + relationship tiers
            ws_a_uuid = UUID(ws_a["id"])
            ag_a_uuid = UUID(agent_a["id"])
            asset_id = uuid4()
            seg_id = uuid4()

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", ws_a["id"]
                    )
                    for uid in (limited_user, public_user, stranger_member):
                        await conn.execute(
                            "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'member')",
                            ws_a_uuid,
                            uid,
                        )
                    await conn.execute(
                        """
                        INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                        VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 100, 'validated')
                        """,
                        asset_id,
                        ws_a_uuid,
                        ag_a_uuid,
                        owner,
                        f"workspaces/{ws_a_uuid}/agents/{ag_a_uuid}/media/{asset_id}/a.wav",
                    )
                    await conn.execute(
                        """
                        INSERT INTO transcript_segments (id, workspace_id, agent_id, media_asset_id, start_ms, end_ms, text)
                        VALUES ($1, $2, $3, $4, 100, 900, 'filter coffee provenance')
                        """,
                        seg_id,
                        ws_a_uuid,
                        ag_a_uuid,
                        asset_id,
                    )
                    m_full = await _seed_memory(
                        conn, ws_a_uuid, ag_a_uuid, asset_id, seg_id,
                        "Secret diary: filter coffee PIN code 1234", "full"
                    )
                    m_lim = await _seed_memory(
                        conn, ws_a_uuid, ag_a_uuid, asset_id, seg_id,
                        "Family likes filter coffee on Sunday mornings", "memory_limited"
                    )
                    m_pub = await _seed_memory(
                        conn, ws_a_uuid, ag_a_uuid, asset_id, seg_id,
                        "Public bio: enjoys filter coffee", "public_only"
                    )
                    await _seed_memory(
                        conn, ws_a_uuid, ag_a_uuid, asset_id, seg_id,
                        "Rejected false claim about filter coffee", "public_only", "rejected"
                    )

            # Configure relationships via API
            await client.put(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/relationships",
                json={"user_id": str(limited_user), "relationship_type": "family", "permission_tier": "memory_limited"},
                headers={"X-User-Id": str(owner)},
            )
            await client.put(
                f"/v1/workspaces/{ws_a['id']}/agents/{agent_a['id']}/relationships",
                json={"user_id": str(public_user), "relationship_type": "guest", "permission_tier": "public_only"},
                headers={"X-User-Id": str(owner)},
            )

            search_body = {"agent_id": agent_a["id"], "query": "filter coffee", "limit": 10}

            # 1. Owner sees all 3 non-rejected memories
            owner_res = (
                await client.post(
                    "/v1/memories/search",
                    json=search_body,
                    headers={"X-User-Id": str(owner), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert {UUID(r["id"]) for r in owner_res} == {m_full, m_lim, m_pub}

            # 2. memory_limited sees memory_limited + public_only (never full or rejected)
            lim_res = (
                await client.post(
                    "/v1/memories/search",
                    json=search_body,
                    headers={"X-User-Id": str(limited_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert {UUID(r["id"]) for r in lim_res} == {m_lim, m_pub}

            # 3. public_only sees ONLY public_only
            pub_res = (
                await client.post(
                    "/v1/memories/search",
                    json=search_body,
                    headers={"X-User-Id": str(public_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert {UUID(r["id"]) for r in pub_res} == {m_pub}

            # 4. Member with NO relationship row sees 0 memories
            stranger_res = (
                await client.post(
                    "/v1/memories/search",
                    json=search_body,
                    headers={"X-User-Id": str(stranger_member), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert stranger_res == []

            # 5. Provenance chain check
            sources = (
                await client.get(
                    f"/v1/memories/{m_pub}/sources",
                    headers={"X-User-Id": str(public_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).json()
            assert len(sources) == 1
            assert sources[0]["media_asset_id"] == str(asset_id)
            assert sources[0]["transcript_segment_id"] == str(seg_id)
            assert sources[0]["source_start_ms"] == 100

            # 6. Cross-tenant isolation: Workspace B user gets 403 on Workspace A and 404 on memory ID in WS B
            assert (
                await client.post(
                    "/v1/memories/search",
                    json=search_body,
                    headers={"X-User-Id": str(ws_b_user), "X-Workspace-Id": ws_a["id"]},
                )
            ).status_code == 403
            assert (
                await client.get(
                    f"/v1/memories/{m_pub}",
                    headers={"X-User-Id": str(ws_b_user), "X-Workspace-Id": ws_b["id"]},
                )
            ).status_code == 404
    finally:
        await pool.close()
