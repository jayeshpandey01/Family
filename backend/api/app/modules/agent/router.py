import asyncio
import base64
import time
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

import asyncpg
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from pydantic import BaseModel, Field

from app.core.auth import authenticate_websocket_user
from app.core.config import get_settings
from app.core.db import (
    TenantContext,
    get_workspace_conn,
    get_workspace_conn_from_header,
    workspace_transaction,
)
from app.core.repository import AgentRepository
from app.modules.agent.audio_stream import (
    CODEC_PCM_24K,
    ClauseChunker,
    check_voice_stream_allowed,
    pack_binary_audio_frame,
    persist_voice_stream_metrics,
    synthesize_and_slice_clause,
)
from app.modules.agent.portrait_stream import (
    CODEC_JPEG_512,
    CODEC_WEBP_512,
    check_visual_likeness_allowed,
    pack_binary_video_frame,
    render_stub_portrait_frame,
)
from app.modules.agent.repository import ConversationRepository
from app.modules.agent.runtime import (
    DeterministicGroundedStubLLM,
    GroundedAgentRuntime,
    LLMProviderProtocol,
    OpenAICompatibleLLMProvider,
)

router = APIRouter(prefix="/agent", tags=["agent"])
agent_workspaces_router = APIRouter(prefix="/workspaces", tags=["agent"])
conversations_router = APIRouter(prefix="/conversations", tags=["conversations"])


class CreateConversationRequest(BaseModel):
    agent_id: UUID
    title: str = Field(default="", max_length=200)


class CreateWorkspaceConversationRequest(BaseModel):
    title: str = Field(default="", max_length=200)


class ConversationOut(BaseModel):
    id: UUID
    workspace_id: UUID
    agent_id: UUID
    user_id: UUID
    title: str
    status: str
    created_at: datetime
    updated_at: datetime


class SendMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class MessageOut(BaseModel):
    id: UUID
    workspace_id: UUID
    conversation_id: UUID
    agent_id: UUID
    sender_type: str
    sender_user_id: UUID | None = None
    content: str
    citations: list[dict[str, Any]] | str = Field(default_factory=list)
    unknown_acknowledged: bool = False
    turn_id: UUID
    created_at: datetime


class ActionEventOut(BaseModel):
    id: UUID
    turn_id: UUID
    action_type: str
    payload: dict[str, Any] | str
    validation_status: str
    rejection_reason: str | None = None
    created_at: datetime


class ConversationHistoryResponse(BaseModel):
    messages: list[MessageOut]
    action_events: list[ActionEventOut]


class TurnResponse(BaseModel):
    turn_id: UUID
    content: str
    citations: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    unknown_acknowledged: bool


def _get_runtime(request: Request | None = None) -> GroundedAgentRuntime:
    if request is not None:
        override = getattr(request.app.state, "agent_runtime", None)
        if override is not None:
            return override
    settings = get_settings()
    provider: LLMProviderProtocol
    if settings.LLM_PROVIDER == "openai" and settings.LLM_API_KEY:
        provider = OpenAICompatibleLLMProvider(settings)
    else:
        provider = DeterministicGroundedStubLLM()
    return GroundedAgentRuntime(llm_provider=provider)


@router.get("/status")
async def agent_status() -> dict[str, str]:
    """Status endpoint for the agent runtime module."""
    return {"module": "agent", "status": "ready"}


@conversations_router.post("", response_model=ConversationOut, status_code=status.HTTP_201_CREATED)
async def create_conversation_canonical(
    body: CreateConversationRequest,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> ConversationOut:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, body.agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    row = await ConversationRepository().create_conversation(
        conn, ctx, agent_id=body.agent_id, title=body.title
    )
    return ConversationOut(**row)


@agent_workspaces_router.post(
    "/{workspace_id}/agents/{agent_id}/conversations",
    response_model=ConversationOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_conversation_scoped(
    agent_id: UUID,
    body: CreateWorkspaceConversationRequest | None = None,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn),
) -> ConversationOut:
    conn, ctx = db
    agent = await AgentRepository().get_by_id(conn, ctx, agent_id)
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")
    row = await ConversationRepository().create_conversation(
        conn, ctx, agent_id=agent_id, title=(body.title if body else "")
    )
    return ConversationOut(**row)


@conversations_router.get("/{conversation_id}/messages", response_model=ConversationHistoryResponse)
async def get_conversation_messages(
    conversation_id: UUID,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> ConversationHistoryResponse:
    conn, ctx = db
    repo = ConversationRepository()
    conv = await repo.get_conversation(conn, ctx, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    msgs = await repo.list_messages(conn, ctx, conversation_id)
    actions = await repo.list_action_events(conn, ctx, conversation_id)
    return ConversationHistoryResponse(
        messages=[MessageOut(**m) for m in msgs],
        action_events=[ActionEventOut(**a) for a in actions],
    )


@conversations_router.post("/{conversation_id}/messages", response_model=TurnResponse)
async def post_conversation_message(
    conversation_id: UUID,
    body: SendMessageRequest,
    request: Request,
    db: tuple[asyncpg.Connection, TenantContext] = Depends(get_workspace_conn_from_header),
) -> TurnResponse:
    conn, ctx = db
    conv_repo = ConversationRepository()
    conv = await conv_repo.get_conversation(conn, ctx, conversation_id)
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")

    agent = await AgentRepository().get_by_id(conn, ctx, conv["agent_id"])
    if agent is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Agent not found")

    turn_id = uuid4()
    runtime = _get_runtime(request)
    text_parts: list[str] = []
    actions: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    unknown_ack = False

    async for ev in runtime.execute_turn_stream(
        conn, ctx, conversation_id, agent, body.content, turn_id
    ):
        if ev["event"] == "agent.text_chunk":
            text_parts.append(ev["text"])
        elif ev["event"] == "agent.action":
            actions.append(ev["action"])
        elif ev["event"] == "turn.complete":
            citations = ev.get("citations", [])
            unknown_ack = bool(ev.get("unknown_acknowledged", False))

    return TurnResponse(
        turn_id=turn_id,
        content="".join(text_parts).strip(),
        citations=citations,
        actions=actions,
        unknown_acknowledged=unknown_ack,
    )


@conversations_router.websocket("/{conversation_id}/stream")
async def stream_conversation(websocket: WebSocket, conversation_id: UUID) -> None:
    ws_raw = websocket.headers.get("x-workspace-id") or websocket.query_params.get("workspace_id")
    if not ws_raw:
        await websocket.close(code=1008, reason="Missing workspace_id")
        return

    try:
        user_id = authenticate_websocket_user(websocket)
        workspace_id = UUID(ws_raw)
    except HTTPException as exc:
        await websocket.close(code=1008, reason=str(exc.detail))
        return
    except ValueError:
        await websocket.close(code=1008, reason="Invalid workspace_id UUID")
        return

    pool: asyncpg.Pool | None = getattr(websocket.app.state.clients, "db_pool", None)
    if pool is None:
        await websocket.close(code=1011, reason="Database unavailable")
        return

    # Verify workspace membership + conversation ownership BEFORE accepting WebSocket
    try:
        async with workspace_transaction(pool, workspace_id, user_id) as (conn, role):
            ctx = TenantContext(
                workspace_id=workspace_id,
                user_id=user_id,
                role=role,
                correlation_id=str(uuid4()),
            )
            conv = await ConversationRepository().get_conversation(conn, ctx, conversation_id)
            if conv is None:
                await websocket.close(code=1008, reason="Conversation not found")
                return
            agent = await AgentRepository().get_by_id(conn, ctx, conv["agent_id"])
            if agent is None:
                await websocket.close(code=1008, reason="Agent not found")
                return
    except HTTPException:
        await websocket.close(code=1008, reason="Forbidden")
        return

    await websocket.accept()
    override_runtime = getattr(websocket.app.state, "agent_runtime", None)
    runtime = override_runtime or _get_runtime()
    active_tasks: dict[str, asyncio.Task[None]] = {}
    send_lock = asyncio.Lock()

    async def _send_json_safe(payload: dict[str, Any]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def _send_bytes_safe(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

    async def _run_turn(
        turn_id: UUID,
        content: str,
        language: str,
        audio_cfg: dict[str, Any],
        video_cfg: dict[str, Any],
    ) -> None:
        audio_enabled = bool(audio_cfg.get("enabled", False))
        codec = str(audio_cfg.get("codec", "pcm"))
        transport = str(audio_cfg.get("transport", "binary"))
        video_enabled = (
            bool(video_cfg.get("enabled", False))
            and str(video_cfg.get("mode", "fallback_2d")) == "fallback_2d"
        )
        video_fps = max(1, min(int(video_cfg.get("fps", 24)), 30))
        video_codec = str(video_cfg.get("codec", "webp"))
        video_codec_id = CODEC_WEBP_512 if video_codec == "webp" else CODEC_JPEG_512

        try:
            async with workspace_transaction(pool, workspace_id, user_id) as (conn, role):
                ctx = TenantContext(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    role=role,
                    correlation_id=str(uuid4()),
                )

                voice_profile: dict[str, Any] | None = None
                if audio_enabled:
                    voice_profile = await check_voice_stream_allowed(conn, pool, ctx, agent["id"])
                    if voice_profile is None:
                        audio_enabled = False

                if video_enabled:
                    video_enabled = await check_visual_likeness_allowed(
                        conn, pool, ctx, agent["id"]
                    )

                chunker = ClauseChunker()
                prev_tail = b""
                seq_num = 0
                video_seq_num = 0
                next_video_pts_ms = 0
                video_step_ms = max(int(1000 / video_fps), 33)
                turn_t0 = time.perf_counter()
                first_audio_ms: float | None = None
                total_audio_frames = 0
                actual_codec_id = CODEC_PCM_24K

                async def _emit_video_until(target_pts_ms: int, is_speaking: bool) -> None:
                    nonlocal video_seq_num, next_video_pts_ms
                    if not video_enabled:
                        return
                    while next_video_pts_ms <= target_pts_ms:
                        frame_bytes = await render_stub_portrait_frame(
                            next_video_pts_ms, is_speaking, video_codec
                        )
                        await _send_bytes_safe(
                            pack_binary_video_frame(
                                turn_id,
                                video_seq_num,
                                video_codec_id,
                                next_video_pts_ms,
                                frame_bytes,
                            )
                        )
                        video_seq_num += 1
                        next_video_pts_ms += video_step_ms
                        await asyncio.sleep(0)

                async def _emit_clause_audio(clause: str) -> None:
                    nonlocal prev_tail, seq_num, first_audio_ms, total_audio_frames, actual_codec_id
                    provider_name = str(voice_profile["provider"]) if voice_profile else "stub"
                    ref_key = str(voice_profile["storage_key"]) if voice_profile else None
                    frames, prev_tail, used_codec = await synthesize_and_slice_clause(
                        clause,
                        codec,
                        prev_tail,
                        language=language,
                        provider=provider_name,
                        reference_storage_key=ref_key,
                    )
                    actual_codec_id = used_codec
                    for frame in frames:
                        if first_audio_ms is None:
                            first_audio_ms = round((time.perf_counter() - turn_t0) * 1000, 2)
                        if transport == "json_b64":
                            await _send_json_safe(
                                {
                                    "event": "agent.audio_chunk",
                                    "format": "opus" if used_codec != CODEC_PCM_24K else "pcm",
                                    "data_b64": base64.b64encode(frame).decode("ascii"),
                                }
                            )
                        else:
                            await _send_bytes_safe(
                                pack_binary_audio_frame(turn_id, seq_num, used_codec, frame)
                            )
                        seq_num += 1
                        total_audio_frames += 1
                        await _emit_video_until(total_audio_frames * 20, True)
                        await asyncio.sleep(0)

                async for ev in runtime.execute_turn_stream(
                    conn, ctx, conversation_id, agent, content, turn_id
                ):
                    if ev["event"] == "agent.text_chunk":
                        await _send_json_safe(ev)
                        if audio_enabled:
                            for clause in chunker.push(ev["text"]):
                                await _emit_clause_audio(clause)
                    elif ev["event"] == "turn.complete":
                        if audio_enabled:
                            for clause in chunker.flush():
                                await _emit_clause_audio(clause)
                        if video_enabled and video_seq_num == 0:
                            await _emit_video_until(0, False)
                        if audio_enabled:
                            audio_dur_ms = total_audio_frames * 20
                            elapsed_ms = (time.perf_counter() - turn_t0) * 1000
                            rtf = round(elapsed_ms / max(audio_dur_ms, 1), 4)
                            codec_name = "opus" if actual_codec_id != CODEC_PCM_24K else "pcm"
                            provider_name = (
                                str(voice_profile["provider"]) if voice_profile else "stub"
                            )
                            await persist_voice_stream_metrics(
                                conn,
                                ctx,
                                agent_id=agent["id"],
                                conversation_id=conversation_id,
                                turn_id=turn_id,
                                language=language,
                                provider=provider_name,
                                codec=codec_name,
                                tts_first_chunk_ms=first_audio_ms or 0.0,
                                tts_rtf=rtf,
                            )
                            redis_client = getattr(websocket.app.state.clients, "redis", None)
                            if get_settings().MOS_EVAL_ENABLED and redis_client is not None:
                                from app.core.queue import RedisStreamEnqueuer

                                await RedisStreamEnqueuer(
                                    redis_client, get_settings().JOB_STREAM_KEY
                                ).enqueue(
                                    job_type="voice.evaluate_mos",
                                    payload={
                                        "workspace_id": str(workspace_id),
                                        "turn_id": str(turn_id),
                                        "language": language,
                                        "reference_storage_key": (
                                            str(voice_profile["storage_key"])
                                            if voice_profile
                                            else None
                                        ),
                                    },
                                    idempotency_key=f"vmos:{turn_id}",
                                    correlation_id=ctx.correlation_id,
                                )
                            await _send_json_safe(
                                {
                                    "event": "voice.metrics",
                                    "turn_id": str(turn_id),
                                    "language": language,
                                    "provider": provider_name,
                                    "codec": codec_name,
                                    "tts_first_chunk_ms": first_audio_ms or 0.0,
                                    "tts_rtf": rtf,
                                    "audio_duration_ms": audio_dur_ms,
                                }
                            )
                        await _send_json_safe(ev)
                    else:
                        await _send_json_safe(ev)
        except asyncio.CancelledError:
            await _send_json_safe({"event": "turn.cancelled", "turn_id": str(turn_id)})
            raise
        finally:
            active_tasks.pop(str(turn_id), None)

    try:
        while True:
            incoming = await websocket.receive_json()
            msg_type = incoming.get("type")
            if msg_type == "turn.cancel":
                cancel_id = str(incoming.get("turn_id", ""))
                task = active_tasks.get(cancel_id)
                if task is not None and not task.done():
                    task.cancel()
                else:
                    await _send_json_safe({"event": "turn.cancelled", "turn_id": cancel_id})
                continue

            if msg_type != "user.message":
                await _send_json_safe(
                    {
                        "event": "system.error",
                        "code": "UNSUPPORTED_MESSAGE",
                        "message": "Expected type='user.message' or 'turn.cancel'",
                    }
                )
                continue

            content = str(incoming.get("content", "")).strip()
            if not content:
                await _send_json_safe(
                    {
                        "event": "system.error",
                        "code": "EMPTY_MESSAGE",
                        "message": "Message content cannot be empty",
                    }
                )
                continue

            turn_id = uuid4()
            lang = str(incoming.get("language", "en"))
            audio_cfg = incoming.get("audio") or {}
            video_cfg = incoming.get("video") or {}
            task = asyncio.create_task(_run_turn(turn_id, content, lang, audio_cfg, video_cfg))
            active_tasks[str(turn_id)] = task
    except WebSocketDisconnect:
        for task in list(active_tasks.values()):
            if not task.done():
                task.cancel()
        return
