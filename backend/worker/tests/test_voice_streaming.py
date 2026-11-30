import io
import os
import struct
import wave
from uuid import uuid4

import asyncpg
import pytest

from worker.voice.mos_eval import MOSEvaluator, MOSResult, persist_mos_scores
from worker.voice.streaming import ClauseChunker, crossfade_pcm16, slice_pcm16_frames

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


def _make_pcm16_sine(num_samples: int, value: int = 1000) -> bytes:
    return struct.pack(f"<{num_samples}h", *([value] * num_samples))


def _make_wav_24k(num_samples: int = 2400) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(_make_pcm16_sine(num_samples, value=1200))
    return buf.getvalue()


def test_clause_chunker_english_and_hindi_danda() -> None:
    chunker = ClauseChunker(min_clause_chars=12)
    emitted: list[str] = []
    for delta in [
        "Namaste! ",
        "Aaj mausam ",
        "bahut accha hai। ",
        "Kya aap chai piyenge?",
    ]:
        emitted.extend(chunker.push(delta))
    emitted.extend(chunker.flush())

    assert len(emitted) >= 2
    assert any("।" in c for c in emitted)
    assert "".join(emitted).replace(" ", "") == (
        "Namaste!Aajmausambahutacchahai।Kyaaapchaipiyenge?"
    )


def test_crossfade_and_slice_pcm16_frames() -> None:
    prev_pcm = _make_pcm16_sine(1200, value=2000)
    next_pcm = _make_pcm16_sine(1200, value=-2000)
    blended = crossfade_pcm16(prev_pcm, next_pcm, fade_samples=288)
    # 2400 + 2400 - 288*2 = 4224 bytes
    assert len(blended) == len(prev_pcm) + len(next_pcm) - 576
    assert blended != prev_pcm + next_pcm

    # 4224 bytes -> 4 full 960B frames + 1 padded 960B frame = 5 frames
    frames = slice_pcm16_frames(blended, frame_bytes=960)
    assert len(frames) == 5
    assert all(len(f) == 960 for f in frames)


@pytest.mark.asyncio
async def test_mos_evaluator_disabled_and_persist_rls() -> None:
    evaluator = MOSEvaluator(enabled=False)
    res_hi = evaluator.evaluate(_make_wav_24k(), language="hi")
    assert isinstance(res_hi, MOSResult)
    assert res_hi.mos_indic is not None
    assert res_hi.mos_utmos is None
    assert res_hi.dnsmos_ovrl > 0

    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    ws_id = uuid4()
    user_id = uuid4()
    agent_id = uuid4()
    conv_id = uuid4()
    turn_id = uuid4()

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO users (id, email, display_name) VALUES ($1, $2, 'MOSUser')",
                user_id,
                f"mos-{user_id.hex[:8]}@example.com",
            )
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                await conn.execute(
                    "INSERT INTO workspaces (id, name, slug) VALUES ($1, 'MOS WS', $2)",
                    ws_id,
                    f"mos-{ws_id.hex[:8]}",
                )
                await conn.execute(
                    "INSERT INTO memberships (workspace_id, user_id, role) VALUES ($1, $2, 'owner')",
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    "INSERT INTO agents (id, workspace_id, display_name, created_by) VALUES ($1, $2, 'MOS Agent', $3)",
                    agent_id,
                    ws_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO conversations (id, workspace_id, agent_id, user_id, title)
                    VALUES ($1, $2, $3, $4, 'MOS Conv')
                    """,
                    conv_id,
                    ws_id,
                    agent_id,
                    user_id,
                )
                await conn.execute(
                    """
                    INSERT INTO voice_stream_metrics (
                        workspace_id, agent_id, conversation_id, turn_id,
                        language, provider, codec, tts_first_chunk_ms, tts_rtf
                    )
                    VALUES ($1, $2, $3, $4, 'hi', 'stub', 'pcm', 35.0, 0.08)
                    """,
                    ws_id,
                    agent_id,
                    conv_id,
                    turn_id,
                )

        scored = MOSResult(
            mos_indic=4.15,
            mos_utmos=None,
            dnsmos_ovrl=4.05,
        )
        await persist_mos_scores(pool, ws_id, turn_id, scored)

        async with pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)",
                    str(ws_id),
                )
                row = await conn.fetchrow(
                    "SELECT mos_indic, mos_utmos, dnsmos_ovrl FROM voice_stream_metrics WHERE turn_id = $1",
                    turn_id,
                )
                assert row is not None
                assert float(row["mos_indic"]) == pytest.approx(4.15)
                assert row["mos_utmos"] is None
                assert float(row["dnsmos_ovrl"]) == pytest.approx(4.05)
    finally:
        await pool.close()


def test_mos_evaluator_enabled_dispatches_live_path(monkeypatch: pytest.MonkeyPatch) -> None:
    evaluator = MOSEvaluator(enabled=True)
    called = {"indic": False, "utmos": False, "dnsmos": False}

    def fake_indic(_pcm: bytes) -> float:
        called["indic"] = True
        return 4.32

    def fake_utmos(_pcm: bytes) -> float:
        called["utmos"] = True
        return 4.41

    def fake_dnsmos(_pcm: bytes) -> float:
        called["dnsmos"] = True
        return 4.12

    monkeypatch.setattr(evaluator, "_score_indic_live", fake_indic)
    monkeypatch.setattr(evaluator, "_score_utmos_live", fake_utmos)
    monkeypatch.setattr(evaluator, "_score_dnsmos_live", fake_dnsmos)

    res_hi = evaluator.evaluate(_make_wav_24k(), language="hi")
    assert called["indic"] is True
    assert called["dnsmos"] is True
    assert res_hi.mos_indic == pytest.approx(4.32)
    assert res_hi.dnsmos_ovrl == pytest.approx(4.12)

    res_en = evaluator.evaluate(_make_wav_24k(), language="en")
    assert called["utmos"] is True
    assert res_en.mos_utmos == pytest.approx(4.41)
