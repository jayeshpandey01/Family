import hashlib
import json
import math
import re
from typing import Any
from uuid import UUID

import asyncpg

from app.core.db import TenantContext

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "at", "be", "by", "did", "do", "does", "for",
        "from", "had", "has", "have", "he", "her", "his", "how", "i", "in", "is",
        "it", "its", "me", "my", "of", "on", "or", "our", "she", "that", "the",
        "their", "them", "they", "this", "to", "us", "was", "we", "were", "what",
        "when", "where", "which", "who", "why", "with", "you", "your",
    }
)

TIER_TO_ALLOWED_VISIBILITY: dict[str, tuple[str, ...]] = {
    "full": ("full", "memory_limited", "public_only"),
    "memory_limited": ("memory_limited", "public_only"),
    "public_only": ("public_only",),
}


def compute_deterministic_embedding(text: str, dim: int = 1536) -> list[float]:
    """Deterministic 1536-dim unit-normalized token-hash embedding matching worker."""
    vec = [0.0] * dim
    raw_tokens = _TOKEN_RE.findall(text.lower())
    tokens = [t for t in raw_tokens if t not in _STOPWORDS] or raw_tokens or ["empty"]
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


class MemoryRepository:
    """Workspace- and relationship-permission-scoped repository for grounded memories."""

    async def resolve_allowed_visibility_tiers(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
    ) -> tuple[str, ...]:
        """Determine allowed memory visibility_tiers for ctx.user_id on agent_id."""
        agent_row = await conn.fetchrow(
            "SELECT created_by FROM agents WHERE workspace_id = $1 AND id = $2",
            ctx.workspace_id,
            agent_id,
        )
        if agent_row is None:
            return ()

        if ctx.role == "owner" or agent_row["created_by"] == ctx.user_id:
            return TIER_TO_ALLOWED_VISIBILITY["full"]

        perm_tier = await conn.fetchval(
            """
            SELECT permission_tier
            FROM relationships
            WHERE workspace_id = $1 AND agent_id = $2 AND user_id = $3
            """,
            ctx.workspace_id,
            agent_id,
            ctx.user_id,
        )
        if perm_tier is None:
            return ()
        return TIER_TO_ALLOWED_VISIBILITY.get(str(perm_tier), ())

    async def _fetch_sources_map(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        memory_ids: list[UUID],
    ) -> dict[UUID, list[dict[str, Any]]]:
        if not memory_ids:
            return {}
        rows = await conn.fetch(
            """
            SELECT id, memory_id, media_asset_id, transcript_segment_id,
                   source_start_ms, source_end_ms, quote, created_at
            FROM memory_sources
            WHERE workspace_id = $1 AND memory_id = ANY($2::uuid[])
            ORDER BY created_at ASC
            """,
            ctx.workspace_id,
            memory_ids,
        )
        out: dict[UUID, list[dict[str, Any]]] = {}
        for r in rows:
            d = dict(r)
            out.setdefault(d["memory_id"], []).append(d)
        return out

    async def hybrid_search(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        query: str,
        query_embedding: list[float] | None = None,
        memory_types: list[str] | None = None,
        include_unverified: bool = True,
        metadata_filter: dict[str, Any] | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        allowed_tiers = await self.resolve_allowed_visibility_tiers(conn, ctx, agent_id)
        if not allowed_tiers:
            return []

        if query_embedding is not None:
            vec = query_embedding
        else:
            from app.modules.memory.embeddings import create_embedding_provider

            vec = (await create_embedding_provider().embed_texts([query]))[0]
        vec_literal = "[" + ",".join(str(x) for x in vec) + "]"
        allowed_verifications = ("candidate", "verified") if include_unverified else ("verified",)
        types_filter = memory_types or ["semantic", "episodic", "conversational"]
        meta_json = json.dumps(metadata_filter or {})
        branch_limit = max(limit * 3, 20)

        vec_rows = await conn.fetch(
            """
            SELECT m.id, m.workspace_id, m.agent_id, m.memory_type, m.content,
                   m.visibility_tier, m.verification_status, m.confidence,
                   m.occurred_at, m.metadata, m.created_at, m.updated_at,
                   (1.0 - (me.embedding <=> $5::vector)) AS vec_score
            FROM memories m
            JOIN memory_embeddings me ON me.memory_id = m.id AND me.workspace_id = m.workspace_id
            WHERE m.workspace_id = $1
              AND m.agent_id = $2
              AND m.visibility_tier = ANY($3::text[])
              AND m.verification_status = ANY($4::text[])
              AND m.memory_type = ANY($6::text[])
              AND m.metadata @> $7::jsonb
            ORDER BY me.embedding <=> $5::vector ASC
            LIMIT $8
            """,
            ctx.workspace_id,
            agent_id,
            list(allowed_tiers),
            list(allowed_verifications),
            vec_literal,
            types_filter,
            meta_json,
            branch_limit,
        )

        kw_rows = await conn.fetch(
            """
            SELECT m.id, m.workspace_id, m.agent_id, m.memory_type, m.content,
                   m.visibility_tier, m.verification_status, m.confidence,
                   m.occurred_at, m.metadata, m.created_at, m.updated_at,
                   ts_rank_cd(m.search_tsv, websearch_to_tsquery('english', $5)) AS kw_score
            FROM memories m
            WHERE m.workspace_id = $1
              AND m.agent_id = $2
              AND m.visibility_tier = ANY($3::text[])
              AND m.verification_status = ANY($4::text[])
              AND m.memory_type = ANY($6::text[])
              AND m.metadata @> $7::jsonb
              AND m.search_tsv @@ websearch_to_tsquery('english', $5)
            ORDER BY kw_score DESC
            LIMIT $8
            """,
            ctx.workspace_id,
            agent_id,
            list(allowed_tiers),
            list(allowed_verifications),
            query,
            types_filter,
            meta_json,
            branch_limit,
        )

        rrf_k = 60.0
        records: dict[UUID, dict[str, Any]] = {}
        scores: dict[UUID, float] = {}

        for rank, r in enumerate(vec_rows, start=1):
            d = dict(r)
            mid = d["id"]
            records[mid] = d
            scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank)

        for rank, r in enumerate(kw_rows, start=1):
            d = dict(r)
            mid = d["id"]
            if mid not in records:
                records[mid] = d
            else:
                records[mid]["kw_score"] = d["kw_score"]
            scores[mid] = scores.get(mid, 0.0) + 1.0 / (rrf_k + rank)

        ranked_ids = sorted(scores.keys(), key=lambda mid: scores[mid], reverse=True)[:limit]
        sources_map = await self._fetch_sources_map(conn, ctx, ranked_ids)

        results: list[dict[str, Any]] = []
        for mid in ranked_ids:
            item = records[mid]
            item["rrf_score"] = round(scores[mid], 6)
            item["vector_score"] = round(float(item.get("vec_score") or 0.0), 6)
            item["keyword_score"] = round(float(item.get("kw_score") or 0.0), 6)
            item["sources"] = sources_map.get(mid, [])
            results.append(item)
        return results

    async def list_memories(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        allowed_tiers = await self.resolve_allowed_visibility_tiers(conn, ctx, agent_id)
        if not allowed_tiers:
            return []
        rows = await conn.fetch(
            """
            SELECT id, workspace_id, agent_id, memory_type, content,
                   visibility_tier, verification_status, confidence,
                   occurred_at, metadata, created_at, updated_at
            FROM memories
            WHERE workspace_id = $1 AND agent_id = $2 AND visibility_tier = ANY($3::text[])
            ORDER BY created_at DESC
            LIMIT $4
            """,
            ctx.workspace_id,
            agent_id,
            list(allowed_tiers),
            min(max(limit, 1), 200),
        )
        return [dict(r) for r in rows]

    async def get_memory(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        memory_id: UUID,
    ) -> dict[str, Any] | None:
        row = await conn.fetchrow(
            """
            SELECT id, workspace_id, agent_id, memory_type, content,
                   visibility_tier, verification_status, confidence,
                   occurred_at, metadata, created_at, updated_at
            FROM memories
            WHERE workspace_id = $1 AND id = $2
            """,
            ctx.workspace_id,
            memory_id,
        )
        if row is None:
            return None
        allowed_tiers = await self.resolve_allowed_visibility_tiers(conn, ctx, row["agent_id"])
        if row["visibility_tier"] not in allowed_tiers:
            return None
        return dict(row)

    async def update_memory(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        memory_id: UUID,
        verification_status: str | None = None,
        visibility_tier: str | None = None,
    ) -> dict[str, Any] | None:
        existing = await self.get_memory(conn, ctx, memory_id)
        if existing is None:
            return None
        row = await conn.fetchrow(
            """
            UPDATE memories
            SET verification_status = COALESCE($3, verification_status),
                visibility_tier = COALESCE($4, visibility_tier),
                updated_at = NOW()
            WHERE workspace_id = $1 AND id = $2
            RETURNING id, workspace_id, agent_id, memory_type, content,
                      visibility_tier, verification_status, confidence,
                      occurred_at, metadata, created_at, updated_at
            """,
            ctx.workspace_id,
            memory_id,
            verification_status,
            visibility_tier,
        )
        return dict(row) if row else None

    async def get_memory_sources(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        memory_id: UUID,
    ) -> list[dict[str, Any]] | None:
        mem = await self.get_memory(conn, ctx, memory_id)
        if mem is None:
            return None
        rows = await conn.fetch(
            """
            SELECT ms.id, ms.memory_id, ms.media_asset_id, ms.transcript_segment_id,
                   ms.source_start_ms, ms.source_end_ms, ms.quote, ms.created_at,
                   ts.speaker_label, ts.language, ts.text AS segment_text,
                   ma.asset_type, ma.storage_key
            FROM memory_sources ms
            LEFT JOIN transcript_segments ts ON ts.id = ms.transcript_segment_id AND ts.workspace_id = ms.workspace_id
            LEFT JOIN media_assets ma ON ma.id = ms.media_asset_id AND ma.workspace_id = ms.workspace_id
            WHERE ms.workspace_id = $1 AND ms.memory_id = $2
            ORDER BY ms.created_at ASC
            """,
            ctx.workspace_id,
            memory_id,
        )
        return [dict(r) for r in rows]
