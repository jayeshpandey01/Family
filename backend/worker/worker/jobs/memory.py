import asyncio
import hashlib
import json
import math
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from worker.core.clients import WorkerClients
from worker.core.config import WorkerSettings, get_worker_settings
from worker.core.logging import get_logger
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)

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


@dataclass(frozen=True)
class TranscriptSegmentRecord:
    id: UUID
    media_asset_id: UUID | None
    start_ms: int
    end_ms: int
    speaker_label: str
    language: str
    text: str


@dataclass(frozen=True)
class ExtractedMemoryCandidate:
    memory_type: str  # semantic | episodic | conversational
    content: str
    visibility_tier: str = "full"
    confidence: float = 0.75
    transcript_segment_id: UUID | None = None
    media_asset_id: UUID | None = None
    source_start_ms: int | None = None
    source_end_ms: int | None = None
    quote: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class MemoryExtractorProtocol(Protocol):
    """Interface for extracting grounded memory candidates from transcript segments."""

    async def extract(
        self, segments: list[TranscriptSegmentRecord], metadata: dict[str, Any]
    ) -> list[ExtractedMemoryCandidate]: ...


class EmbeddingProviderProtocol(Protocol):
    """Interface for generating 1536-dim unit-normalized embeddings."""

    model_name: str

    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class DeterministicHashEmbedder:
    """Offline 1536-dim unit-normalized token-hash embedder for deterministic RAG tests."""

    model_name = "text-embedding-3-small"

    def __init__(self, dim: int = 1536) -> None:
        self._dim = dim

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self._dim
            raw_tokens = _TOKEN_RE.findall(text.lower())
            tokens = [t for t in raw_tokens if t not in _STOPWORDS] or raw_tokens or ["empty"]
            for tok in tokens:
                digest = hashlib.sha256(tok.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "little") % self._dim
                sign = 1.0 if (digest[4] & 1) == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([round(v / norm, 6) for v in vec])
        return vectors


class OpenAIEmbeddingProvider:
    """OpenAI-compatible /embeddings provider matching API retrieval space."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model_name: str = "text-embedding-3-small",
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model_name = model_name

    def _post_embeddings_sync(self, texts: list[str]) -> list[list[float]]:
        req = urllib.request.Request(
            f"{self._base_url}/embeddings",
            data=json.dumps({"model": self.model_name, "input": texts}).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        ordered = sorted(payload["data"], key=lambda item: item["index"])
        return [list(item["embedding"]) for item in ordered]

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        return await asyncio.to_thread(self._post_embeddings_sync, texts)


def create_worker_embedding_provider(
    settings: WorkerSettings | None = None,
) -> EmbeddingProviderProtocol:
    """Select live OpenAI-compatible embeddings when configured, otherwise deterministic stub."""
    cfg = settings or get_worker_settings()
    if cfg.LLM_PROVIDER != "stub" and cfg.LLM_API_KEY:
        return OpenAIEmbeddingProvider(api_key=cfg.LLM_API_KEY, base_url=cfg.LLM_BASE_URL)
    return DeterministicHashEmbedder()


class DeterministicMemoryExtractor:
    """Rule-based grounded memory extractor for offline/CI execution."""

    async def extract(
        self, segments: list[TranscriptSegmentRecord], metadata: dict[str, Any]
    ) -> list[ExtractedMemoryCandidate]:
        candidates: list[ExtractedMemoryCandidate] = []
        for seg in segments:
            cleaned = seg.text.strip()
            if not cleaned:
                continue
            lowered = cleaned.lower()
            mem_type = (
                "episodic"
                if any(kw in lowered for kw in ("yesterday", "last", "trip", "went", "202"))
                else "semantic"
            )
            candidates.append(
                ExtractedMemoryCandidate(
                    memory_type=mem_type,
                    content=cleaned,
                    visibility_tier="full",
                    confidence=0.8,
                    transcript_segment_id=seg.id,
                    media_asset_id=seg.media_asset_id,
                    source_start_ms=seg.start_ms,
                    source_end_ms=seg.end_ms,
                    quote=cleaned[:300],
                    metadata={"language": seg.language, "speaker": seg.speaker_label, **metadata},
                )
            )
        return candidates


class MemoryExtractAndIndexHandler:
    """Extracts grounded memories, provenance links, and pgvector embeddings idempotently."""

    job_type = "memory.index"

    def __init__(
        self,
        clients: WorkerClients,
        extractor: MemoryExtractorProtocol | None = None,
        embedder: EmbeddingProviderProtocol | None = None,
    ) -> None:
        self._clients = clients
        self._extractor: MemoryExtractorProtocol = extractor or DeterministicMemoryExtractor()
        self._embedder: EmbeddingProviderProtocol = embedder or DeterministicHashEmbedder()

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        workspace_id = UUID(payload["workspace_id"])
        agent_id = UUID(payload["agent_id"])
        media_asset_id_raw: str | None = payload.get("media_asset_id")
        media_asset_id = UUID(media_asset_id_raw) if media_asset_id_raw else None

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )
                consent = await conn.fetchrow(
                    """
                    SELECT status, revoked_at FROM agent_consents
                    WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = 'memory_ingestion'
                    ORDER BY granted_at DESC, id DESC
                    LIMIT 1
                    """,
                    workspace_id,
                    agent_id,
                )
                if (
                    consent is None
                    or consent["status"] != "granted"
                    or consent["revoked_at"] is not None
                ):
                    logger.warning("memory_index_blocked_consent", agent_id=str(agent_id))
                    return {"status": "failed", "reason": "consent_revoked"}

                if media_asset_id is not None:
                    seg_rows = await conn.fetch(
                        """
                        SELECT id, media_asset_id, start_ms, end_ms, speaker_label, language, text
                        FROM transcript_segments
                        WHERE workspace_id = $1 AND agent_id = $2 AND media_asset_id = $3
                        ORDER BY start_ms ASC
                        """,
                        workspace_id,
                        agent_id,
                        media_asset_id,
                    )
                else:
                    seg_rows = await conn.fetch(
                        """
                        SELECT id, media_asset_id, start_ms, end_ms, speaker_label, language, text
                        FROM transcript_segments
                        WHERE workspace_id = $1 AND agent_id = $2
                        ORDER BY created_at ASC, start_ms ASC
                        """,
                        workspace_id,
                        agent_id,
                    )

        segments = [
            TranscriptSegmentRecord(
                id=r["id"],
                media_asset_id=r["media_asset_id"],
                start_ms=r["start_ms"],
                end_ms=r["end_ms"],
                speaker_label=r["speaker_label"],
                language=r["language"],
                text=r["text"],
            )
            for r in seg_rows
        ]
        if not segments:
            return {"status": "completed", "indexed_count": 0}

        await ctx.heartbeat({"stage": "extracting_memories"})
        candidates = await self._extractor.extract(segments, {})
        if not candidates:
            return {"status": "completed", "indexed_count": 0}

        await ctx.heartbeat({"stage": "embedding_memories"})
        vectors = await self._embedder.embed_texts([c.content for c in candidates])

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(workspace_id),
                )

                # Idempotency: purge prior memories tied to target media_asset_id (or segments)
                if media_asset_id is not None:
                    await conn.execute(
                        """
                        DELETE FROM memories
                        WHERE workspace_id = $1 AND agent_id = $2
                          AND id IN (
                              SELECT memory_id FROM memory_sources
                              WHERE workspace_id = $1 AND media_asset_id = $3
                          )
                        """,
                        workspace_id,
                        agent_id,
                        media_asset_id,
                    )
                else:
                    seg_ids = [s.id for s in segments]
                    await conn.execute(
                        """
                        DELETE FROM memories
                        WHERE workspace_id = $1 AND agent_id = $2
                          AND id IN (
                              SELECT memory_id FROM memory_sources
                              WHERE workspace_id = $1 AND transcript_segment_id = ANY($3::uuid[])
                          )
                        """,
                        workspace_id,
                        agent_id,
                        seg_ids,
                    )

                for cand, vec in zip(candidates, vectors, strict=True):
                    mem_id = await conn.fetchval(
                        """
                        INSERT INTO memories (
                            workspace_id, agent_id, memory_type, content,
                            visibility_tier, verification_status, confidence, metadata
                        )
                        VALUES ($1, $2, $3, $4, $5, 'candidate', $6, $7::jsonb)
                        RETURNING id
                        """,
                        workspace_id,
                        agent_id,
                        cand.memory_type,
                        cand.content,
                        cand.visibility_tier,
                        cand.confidence,
                        json.dumps(cand.metadata),
                    )
                    await conn.execute(
                        """
                        INSERT INTO memory_sources (
                            workspace_id, agent_id, memory_id, media_asset_id,
                            transcript_segment_id, source_start_ms, source_end_ms, quote
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                        """,
                        workspace_id,
                        agent_id,
                        mem_id,
                        cand.media_asset_id,
                        cand.transcript_segment_id,
                        cand.source_start_ms,
                        cand.source_end_ms,
                        cand.quote,
                    )
                    vec_literal = "[" + ",".join(str(x) for x in vec) + "]"
                    await conn.execute(
                        """
                        INSERT INTO memory_embeddings (
                            workspace_id, agent_id, memory_id, embedding, embedding_model
                        )
                        VALUES ($1, $2, $3, $4::vector, $5)
                        """,
                        workspace_id,
                        agent_id,
                        mem_id,
                        vec_literal,
                        self._embedder.model_name,
                    )

                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, 'memory.indexed', 'agent', $2, $3, $4::jsonb)
                    """,
                    workspace_id,
                    str(agent_id),
                    ctx.correlation_id,
                    json.dumps(
                        {
                            "indexed_count": len(candidates),
                            "media_asset_id": str(media_asset_id) if media_asset_id else None,
                        }
                    ),
                )

        logger.info("memory_indexed", agent_id=str(agent_id), indexed_count=len(candidates))
        return {"status": "completed", "indexed_count": len(candidates)}
