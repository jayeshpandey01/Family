"""Shared embedding provider protocol for API hybrid search."""

import hashlib
import math
import re
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings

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


class EmbeddingProviderProtocol(Protocol):
    """Interface for generating 1536-dim unit-normalized embeddings."""

    model_name: str

    async def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


class DeterministicHashEmbeddingProvider:
    """Offline 1536-dim unit-normalized token-hash embedder matching Worker/Eval space."""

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
    """OpenAI-compatible /embeddings provider for production semantic retrieval."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model_name: str = "text-embedding-3-small",
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model_name = model_name

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.post(
                f"{self._base_url}/embeddings",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self.model_name, "input": texts},
            )
            res.raise_for_status()
            data = res.json()["data"]
        ordered = sorted(data, key=lambda item: item["index"])
        return [list(item["embedding"]) for item in ordered]


def create_embedding_provider(settings: Settings | None = None) -> EmbeddingProviderProtocol:
    """Select live OpenAI-compatible embeddings when configured, otherwise deterministic stub."""
    cfg = settings or get_settings()
    if cfg.LLM_PROVIDER != "stub" and cfg.LLM_API_KEY:
        return OpenAIEmbeddingProvider(api_key=cfg.LLM_API_KEY, base_url=cfg.LLM_BASE_URL)
    return DeterministicHashEmbeddingProvider()
