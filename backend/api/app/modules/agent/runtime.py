import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

import asyncpg
import httpx

from app.core.config import Settings
from app.core.db import TenantContext
from app.modules.agent.actions import validate_and_filter_actions
from app.modules.agent.repository import ConversationRepository
from app.modules.memory.repository import MemoryRepository


@dataclass(frozen=True)
class RuntimeChunk:
    """Single streaming unit emitted by an LLM provider."""

    text_delta: str = ""
    raw_actions: list[dict[str, Any]] = field(default_factory=list)


class LLMProviderProtocol(Protocol):
    """Pluggable LLM provider interface for grounded agent turns."""

    def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]: ...


class DeterministicGroundedStubLLM:
    """Offline/CI grounded LLM synthesizing responses strictly from retrieved_memories."""

    async def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]:
        if not retrieved_memories:
            text = (
                "I don't have any verified or stored memories about that yet, "
                "so I cannot answer from memory without guessing."
            )
            for word in text.split(" "):
                yield RuntimeChunk(text_delta=word + " ")
            yield RuntimeChunk(
                raw_actions=[
                    {
                        "action_type": "expression",
                        "mood": "thoughtful",
                        "intensity": 0.5,
                        "duration_ms": 1500,
                    },
                    {"action_type": "animation", "clip": "thinking", "loop": False},
                ]
            )
            return

        top = retrieved_memories[0]
        mem_id = str(top["id"])
        status_note = (
            "unverified candidate memory"
            if top.get("verification_status") == "candidate"
            else "verified memory"
        )
        reply = f"Based on {status_note} [mem:{mem_id}]: {top['content']}"
        for idx in range(0, len(reply), 24):
            yield RuntimeChunk(text_delta=reply[idx : idx + 24])

        yield RuntimeChunk(
            raw_actions=[
                {
                    "action_type": "expression",
                    "mood": "warm",
                    "intensity": 0.7,
                    "duration_ms": 1800,
                },
                {"action_type": "look_at", "target": "user"},
            ]
        )


class OpenAICompatibleLLMProvider:
    """HTTP streaming adapter for OpenAI-compatible chat completions."""

    def __init__(self, settings: Settings) -> None:
        self._api_key = settings.LLM_API_KEY
        self._model = settings.LLM_MODEL
        self._base_url = settings.LLM_BASE_URL.rstrip("/")

    async def stream_turn(
        self,
        system_prompt: str,
        history: list[dict[str, Any]],
        retrieved_memories: list[dict[str, Any]],
        user_message: str,
    ) -> AsyncIterator[RuntimeChunk]:
        mem_lines = [
            f"- [mem:{m['id']}] ({m['verification_status']}, {m['memory_type']}): {m['content']}"
            for m in retrieved_memories
        ]
        context_block = "\n".join(mem_lines) if mem_lines else "(No supporting memories found)"
        messages = [
            {"role": "system", "content": f"{system_prompt}\n\nRetrieved Memories:\n{context_block}"},
            *[
                {
                    "role": "assistant" if h["sender_type"] == "agent" else "user",
                    "content": h["content"],
                }
                for h in history[-8:]
            ],
            {"role": "user", "content": user_message},
        ]

        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST",
                f"{self._base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={"model": self._model, "messages": messages, "stream": True},
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    chunk = json.loads(data)
                    delta = chunk["choices"][0].get("delta", {})
                    if delta.get("content"):
                        yield RuntimeChunk(text_delta=delta["content"])


def build_system_prompt(agent_name: str, persona_summary: str) -> str:
    return (
        f"You are {agent_name}. {persona_summary}\n"
        "Strict Grounding Rules:\n"
        "1. Answer ONLY using the provided Retrieved Memories and persona summary.\n"
        "2. Distinguish 'verified' vs 'candidate' memories; never state candidate claims as guaranteed facts.\n"
        "3. If no retrieved memory supports the question, explicitly acknowledge what is unknown.\n"
        "4. Always disclose your AI simulation identity if asked.\n"
        "5. Emit only allowlisted structured actions (expression, look_at, animation, focus_object)."
    )


def build_citations(retrieved_memories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for m in retrieved_memories:
        sources = m.get("sources") or []
        first_src = sources[0] if sources else {}
        citations.append(
            {
                "memory_id": str(m["id"]),
                "media_asset_id": str(first_src["media_asset_id"])
                if first_src.get("media_asset_id")
                else None,
                "start_ms": first_src.get("source_start_ms"),
                "end_ms": first_src.get("source_end_ms"),
                "quote": first_src.get("quote") or m["content"][:200],
                "verification_status": m["verification_status"],
            }
        )
    return citations


class GroundedAgentRuntime:
    """Orchestrates memory retrieval, LLM streaming, action validation, and persistence."""

    def __init__(self, llm_provider: LLMProviderProtocol | None = None) -> None:
        self._llm: LLMProviderProtocol = llm_provider or DeterministicGroundedStubLLM()

    async def retrieve_grounded_memories(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        agent_id: UUID,
        query: str,
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        results = await MemoryRepository().hybrid_search(
            conn,
            ctx,
            agent_id=agent_id,
            query=query,
            include_unverified=True,
            limit=limit,
        )
        # Filter out zero-overlap noise when neither keyword nor meaningful vector match exists
        return [
            r
            for r in results
            if r.get("keyword_score", 0.0) > 0.0 or r.get("vector_score", 0.0) >= 0.2
        ]

    async def execute_turn_stream(
        self,
        conn: asyncpg.Connection,
        ctx: TenantContext,
        conversation_id: UUID,
        agent_row: dict[str, Any],
        user_message: str,
        turn_id: UUID,
    ) -> AsyncIterator[dict[str, Any]]:
        conv_repo = ConversationRepository()
        agent_id = UUID(str(agent_row["id"]))

        await conv_repo.add_message(
            conn,
            ctx,
            conversation_id=conversation_id,
            agent_id=agent_id,
            sender_type="user",
            content=user_message,
            turn_id=turn_id,
            sender_user_id=ctx.user_id,
        )

        history = await conv_repo.list_messages(conn, ctx, conversation_id, limit=20)
        memories = await self.retrieve_grounded_memories(conn, ctx, agent_id, user_message)
        system_prompt = build_system_prompt(
            agent_row["display_name"], agent_row.get("persona_summary", "")
        )

        full_text_parts: list[str] = []
        raw_actions: list[dict[str, Any]] = []

        async for chunk in self._llm.stream_turn(system_prompt, history, memories, user_message):
            if chunk.text_delta:
                full_text_parts.append(chunk.text_delta)
                yield {"event": "agent.text_chunk", "text": chunk.text_delta}
            if chunk.raw_actions:
                raw_actions.extend(chunk.raw_actions)

        accepted, rejected = validate_and_filter_actions(raw_actions)

        for rej in rejected:
            await conv_repo.record_action_event(
                conn,
                ctx,
                conversation_id=conversation_id,
                agent_id=agent_id,
                turn_id=turn_id,
                action_type=rej.action_type,
                payload=rej.raw_action,
                validation_status="rejected",
                rejection_reason=rej.reason,
            )

        for act in accepted:
            act_dict = act.model_dump()
            await conv_repo.record_action_event(
                conn,
                ctx,
                conversation_id=conversation_id,
                agent_id=agent_id,
                turn_id=turn_id,
                action_type=act.action_type,
                payload=act_dict,
                validation_status="accepted",
            )
            yield {"event": "agent.action", "action": act_dict}

        unknown_acknowledged = len(memories) == 0
        citations = build_citations(memories) if memories else []
        final_text = "".join(full_text_parts).strip()

        await conv_repo.add_message(
            conn,
            ctx,
            conversation_id=conversation_id,
            agent_id=agent_id,
            sender_type="agent",
            content=final_text,
            turn_id=turn_id,
            citations=citations,
            unknown_acknowledged=unknown_acknowledged,
        )

        yield {"event": "agent.citations", "citations": citations}
        yield {
            "event": "turn.complete",
            "turn_id": str(turn_id),
            "citations": citations,
            "unknown_acknowledged": unknown_acknowledged,
        }
