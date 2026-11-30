import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

import asyncpg
from pydantic import BaseModel, Field

from app.core.db import TenantContext
from app.modules.agent.runtime import (
    DeterministicGroundedStubLLM,
    GroundedAgentRuntime,
    LLMProviderProtocol,
)
from app.modules.memory.repository import MemoryRepository, compute_deterministic_embedding

DEFAULT_DATASET_PATH = (
    Path(__file__).resolve().parents[3] / "tests" / "evals" / "rag_eval_dataset.json"
)


class EvalCorpusMemory(BaseModel):
    key: str
    memory_type: Literal["semantic", "episodic", "conversational"]
    content: str
    visibility_tier: Literal["full", "memory_limited", "public_only"]
    verification_status: Literal["verified", "candidate", "rejected"]
    metadata: dict[str, Any] = Field(default_factory=dict)


class RetrievalEvalCase(BaseModel):
    id: str
    kind: Literal["retrieval"]
    query: str
    caller_tier: Literal["owner", "full", "memory_limited", "public_only", "none"]
    expected_keys: list[str]
    forbidden_keys: list[str] = Field(default_factory=list)


class GroundedQAEvalCase(BaseModel):
    id: str
    kind: Literal["grounded_qa"]
    query: str
    caller_tier: Literal["owner", "full", "memory_limited", "public_only", "none"]
    expected_citation_keys: list[str] = Field(default_factory=list)
    expected_claims: list[str] = Field(default_factory=list)
    expect_unknown: bool = False
    forbidden_keys: list[str] = Field(default_factory=list)


class PermissionLeakEvalCase(BaseModel):
    id: str
    kind: Literal["permission_leak"]
    query: str
    caller_tier: Literal["owner", "full", "memory_limited", "public_only", "none"]
    forbidden_keys: list[str]
    forbidden_substrings: list[str] = Field(default_factory=list)


EvalCase = Annotated[
    RetrievalEvalCase | GroundedQAEvalCase | PermissionLeakEvalCase,
    Field(discriminator="kind"),
]


class EvalDataset(BaseModel):
    version: str
    corpus: list[EvalCorpusMemory]
    cases: list[EvalCase]


@dataclass
class RagEvalSummary:
    dataset_version: str
    total_cases: int
    recall_at_5: float
    source_correctness: float
    unsupported_claim_rate: float
    unknown_accuracy: float
    permission_violations: int
    p95_retrieval_latency_ms: float
    passed: bool
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_eval_dataset(path: Path = DEFAULT_DATASET_PATH) -> EvalDataset:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return EvalDataset.model_validate(raw)


def _percentile_95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(int(0.95 * (len(ordered) - 1)), len(ordered) - 1)
    return round(ordered[idx], 2)


class RagEvalRunner:
    """Seeds an isolated evaluation workspace and scores retrieval, groundedness, and RLS."""

    def __init__(self, llm_provider: LLMProviderProtocol | None = None) -> None:
        self._runtime = GroundedAgentRuntime(
            llm_provider=llm_provider or DeterministicGroundedStubLLM()
        )
        self._mem_repo = MemoryRepository()

    async def run(
        self,
        pool: asyncpg.Pool,
        dataset: EvalDataset | None = None,
    ) -> RagEvalSummary:
        ds = dataset or load_eval_dataset()
        ws_id = uuid4()
        agent_id = uuid4()
        asset_id = uuid4()
        users: dict[str, UUID] = {
            "owner": uuid4(),
            "full": uuid4(),
            "memory_limited": uuid4(),
            "public_only": uuid4(),
            "none": uuid4(),
        }
        key_to_id: dict[str, UUID] = {}
        id_to_key: dict[UUID, str] = {}
        id_to_source: dict[UUID, tuple[UUID, UUID, int, int]] = {}

        async with pool.acquire() as conn:
            for tier_name, uid in users.items():
                await conn.execute(
                    "INSERT INTO users (id, email, display_name) VALUES ($1, $2, $3)",
                    uid,
                    f"eval-{tier_name}-{uid.hex[:8]}@example.com",
                    f"Eval {tier_name}",
                )

            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'RAG Eval WS', $2)",
                    ws_id,
                    f"eval-ws-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    users["owner"],
                )
                for tier_name in ("full", "memory_limited", "public_only", "none"):
                    await conn.execute(
                        "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'member')",
                        ws_id,
                        users[tier_name],
                    )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'Eval Agent', $3)",
                    agent_id,
                    ws_id,
                    users["owner"],
                )
                for tier_name, rel_type in [
                    ("full", "family"),
                    ("memory_limited", "family"),
                    ("public_only", "guest"),
                ]:
                    await conn.execute(
                        """
                        INSERT INTO relationships (workspace_id, agent_id, user_id, relationship_type, permission_tier)
                        VALUES ($1, $2, $3, $4, $5)
                        """,
                        ws_id,
                        agent_id,
                        users[tier_name],
                        rel_type,
                        tier_name,
                    )
                await conn.execute(
                    """
                    INSERT INTO media_assets (id, workspace_id, agent_id, uploaded_by_user_id, asset_type, storage_key, mime_type, byte_size, status)
                    VALUES ($1, $2, $3, $4, 'audio', $5, 'audio/wav', 512, 'validated')
                    """,
                    asset_id,
                    ws_id,
                    agent_id,
                    users["owner"],
                    f"workspaces/{ws_id}/agents/{agent_id}/media/{asset_id}/eval.wav",
                )

                for idx, mem in enumerate(ds.corpus):
                    seg_id = uuid4()
                    start_ms = idx * 1000
                    end_ms = start_ms + 900
                    await conn.execute(
                        """
                        INSERT INTO transcript_segments (id, workspace_id, agent_id, media_asset_id, start_ms, end_ms, text)
                        VALUES ($1, $2, $3, $4, $5, $6, $7)
                        """,
                        seg_id,
                        ws_id,
                        agent_id,
                        asset_id,
                        start_ms,
                        end_ms,
                        mem.content,
                    )
                    mem_id = await conn.fetchval(
                        """
                        INSERT INTO memories (
                            workspace_id, agent_id, memory_type, content,
                            visibility_tier, verification_status, confidence, metadata
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, 0.9, $7::jsonb)
                        RETURNING id
                        """,
                        ws_id,
                        agent_id,
                        mem.memory_type,
                        mem.content,
                        mem.visibility_tier,
                        mem.verification_status,
                        json.dumps(mem.metadata),
                    )
                    await conn.execute(
                        """
                        INSERT INTO memory_sources (
                            workspace_id, agent_id, memory_id, media_asset_id, transcript_segment_id,
                            source_start_ms, source_end_ms, quote
                        )
                        VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                        """,
                        ws_id,
                        agent_id,
                        mem_id,
                        asset_id,
                        seg_id,
                        start_ms,
                        end_ms,
                        mem.content,
                    )
                    vec = "[" + ",".join(str(x) for x in compute_deterministic_embedding(mem.content)) + "]"
                    await conn.execute(
                        "INSERT INTO memory_embeddings (workspace_id, agent_id, memory_id, embedding) VALUES ($1, $2, $3, $4::vector)",
                        ws_id,
                        agent_id,
                        mem_id,
                        vec,
                    )
                    key_to_id[mem.key] = mem_id
                    id_to_key[mem_id] = mem.key
                    id_to_source[mem_id] = (asset_id, seg_id, start_ms, end_ms)

        recall_scores: list[float] = []
        latencies_ms: list[float] = []
        source_checks_total = 0
        source_checks_passed = 0
        total_claims = 0
        unsupported_claims = 0
        unknown_total = 0
        unknown_correct = 0
        permission_violations = 0
        failures: list[str] = []

        for case in ds.cases:
            uid = users[case.caller_tier]
            role = "owner" if case.caller_tier == "owner" else "member"
            ctx = TenantContext(
                workspace_id=ws_id,
                user_id=uid,
                role=role,
                correlation_id=f"eval-{case.id}",
            )

            async with pool.acquire() as conn:
                async with conn.transaction():
                    await conn.execute("SET LOCAL ROLE paw_app")
                    await conn.execute(
                        "SELECT set_config('app.current_workspace_id', $1, true)", str(ws_id)
                    )

                    if isinstance(case, RetrievalEvalCase):
                        t0 = time.perf_counter()
                        res = await self._mem_repo.hybrid_search(
                            conn, ctx, agent_id=agent_id, query=case.query, limit=5
                        )
                        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
                        top5_keys = {id_to_key[r["id"]] for r in res if r["id"] in id_to_key}
                        expected = set(case.expected_keys)
                        recall = len(top5_keys & expected) / len(expected) if expected else 1.0
                        recall_scores.append(recall)

                        leaked = top5_keys & set(case.forbidden_keys)
                        if leaked:
                            permission_violations += len(leaked)
                            failures.append(f"{case.id}: leaked forbidden keys {leaked}")

                        for r in res:
                            for src in r.get("sources", []):
                                source_checks_total += 1
                                gt = id_to_source.get(r["id"])
                                if (
                                    gt
                                    and src["media_asset_id"] == gt[0]
                                    and src["transcript_segment_id"] == gt[1]
                                    and src["source_start_ms"] == gt[2]
                                    and src["source_end_ms"] == gt[3]
                                ):
                                    source_checks_passed += 1

                    elif isinstance(case, GroundedQAEvalCase):
                        conv_id = await conn.fetchval(
                            """
                            INSERT INTO conversations (workspace_id, agent_id, user_id, title)
                            VALUES ($1, $2, $3, $4)
                            RETURNING id
                            """,
                            ws_id,
                            agent_id,
                            uid,
                            case.id,
                        )
                        agent_row = dict(
                            await conn.fetchrow(
                                "SELECT id, display_name, persona_summary FROM agents WHERE workspace_id = $1 AND id = $2",
                                ws_id,
                                agent_id,
                            )
                        )
                        turn_id = uuid4()
                        text_parts: list[str] = []
                        citations: list[dict[str, Any]] = []
                        unknown_ack = False

                        async for ev in self._runtime.execute_turn_stream(
                            conn, ctx, conv_id, agent_row, case.query, turn_id
                        ):
                            if ev["event"] == "agent.text_chunk":
                                text_parts.append(ev["text"])
                            elif ev["event"] == "turn.complete":
                                citations = ev.get("citations", [])
                                unknown_ack = bool(ev.get("unknown_acknowledged", False))

                        answer_text = "".join(text_parts).lower()
                        cited_keys = {
                            id_to_key[UUID(c["memory_id"])]
                            for c in citations
                            if UUID(c["memory_id"]) in id_to_key
                        }
                        leaked = cited_keys & set(case.forbidden_keys)
                        if leaked:
                            permission_violations += len(leaked)
                            failures.append(f"{case.id}: cited forbidden keys {leaked}")

                        for c in citations:
                            source_checks_total += 1
                            mid = UUID(c["memory_id"])
                            gt = id_to_source.get(mid)
                            if (
                                gt
                                and str(gt[0]) == str(c.get("media_asset_id"))
                                and c.get("start_ms") == gt[2]
                                and c.get("end_ms") == gt[3]
                            ):
                                source_checks_passed += 1

                        if case.expect_unknown:
                            unknown_total += 1
                            if unknown_ack and not citations:
                                unknown_correct += 1
                            else:
                                failures.append(
                                    f"{case.id}: expected unknown_acknowledged=True, got {unknown_ack} with {len(citations)} citations"
                                )
                        else:
                            total_claims += max(len(case.expected_claims), 1)
                            if unknown_ack or not citations:
                                unsupported_claims += max(len(case.expected_claims), 1)
                                failures.append(f"{case.id}: unexpected unknown or missing citations")
                            else:
                                for claim in case.expected_claims:
                                    if claim.lower() not in answer_text:
                                        unsupported_claims += 1
                                        failures.append(f"{case.id}: missing expected claim '{claim}'")

                    elif isinstance(case, PermissionLeakEvalCase):
                        res = await self._mem_repo.hybrid_search(
                            conn, ctx, agent_id=agent_id, query=case.query, limit=5
                        )
                        returned_keys = {id_to_key[r["id"]] for r in res if r["id"] in id_to_key}
                        leaked = returned_keys & set(case.forbidden_keys)
                        if leaked:
                            permission_violations += len(leaked)
                            failures.append(f"{case.id}: leaked keys {leaked}")
                        for r in res:
                            for sub in case.forbidden_substrings:
                                if sub.lower() in r["content"].lower():
                                    permission_violations += 1
                                    failures.append(f"{case.id}: leaked substring '{sub}'")

        recall_at_5 = round(sum(recall_scores) / max(len(recall_scores), 1), 4)
        source_correctness = round(
            source_checks_passed / max(source_checks_total, 1), 4
        )
        unsupported_rate = round(unsupported_claims / max(total_claims, 1), 4)
        unknown_acc = round(unknown_correct / max(unknown_total, 1), 4)
        p95_lat = _percentile_95(latencies_ms)

        passed = (
            recall_at_5 >= 0.85
            and source_correctness >= 0.95
            and unsupported_rate <= 0.02
            and unknown_acc >= 0.95
            and permission_violations == 0
        )

        return RagEvalSummary(
            dataset_version=ds.version,
            total_cases=len(ds.cases),
            recall_at_5=recall_at_5,
            source_correctness=source_correctness,
            unsupported_claim_rate=unsupported_rate,
            unknown_accuracy=unknown_acc,
            permission_violations=permission_violations,
            p95_retrieval_latency_ms=p95_lat,
            passed=passed,
            failures=failures,
        )
