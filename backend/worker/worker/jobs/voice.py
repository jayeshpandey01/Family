import asyncio
import json
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any
from uuid import UUID

from worker.core.clients import WorkerClients
from worker.core.config import WorkerSettings, get_worker_settings
from worker.core.logging import get_logger
from worker.voice.interfaces import TTSAdapterProtocol, VoiceSynthesizeRequest
from worker.voice.router import select_tts_adapter
from worker.workflows.interfaces import JobContext

logger = get_logger(__name__)


async def _has_voice_consent(conn: Any, workspace_id: UUID, agent_id: UUID) -> bool:
    row = await conn.fetchrow(
        """
        SELECT status, revoked_at FROM agent_consents
        WHERE workspace_id = $1 AND agent_id = $2 AND consent_type = 'voice_cloning'
        ORDER BY granted_at DESC, id DESC
        LIMIT 1
        """,
        workspace_id,
        agent_id,
    )
    return row is not None and row["status"] == "granted" and row["revoked_at"] is None


def _normalize_ref_audio_sync(input_path: Path, output_wav: Path) -> int:
    """Normalize and trim reference clip to 24 kHz mono 16-bit PCM WAV (max 15s)."""
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(input_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-t",
            "15",
            str(output_wav),
        ],
        check=True,
        capture_output=True,
    )
    with wave.open(str(output_wav), "rb") as wf:
        frames = wf.getnframes()
        rate = wf.getframerate() or 24000
        return int((frames / rate) * 1000)


class VoiceProfilePrepareHandler:
    """Normalizes a 24 kHz mono reference clip and marks voice_profiles ready."""

    job_type = "voice.profile_prepare"

    def __init__(self, clients: WorkerClients, s3_bucket: str) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        voice_job_id = UUID(payload["voice_job_id"])
        workspace_id = UUID(payload["workspace_id"])
        agent_id = UUID(payload["agent_id"])
        profile_id = UUID(payload["voice_profile_id"])
        media_asset_id = UUID(payload["reference_media_asset_id"])

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(workspace_id)
                )
                if not await _has_voice_consent(conn, workspace_id, agent_id):
                    await conn.execute(
                        """
                        UPDATE voice_jobs
                        SET status = 'failed', error_message = 'consent_revoked', completed_at = NOW()
                        WHERE workspace_id = $1 AND id = $2
                        """,
                        workspace_id,
                        voice_job_id,
                    )
                    return {"status": "failed", "reason": "consent_revoked"}

                asset = await conn.fetchrow(
                    """
                    SELECT storage_key FROM media_assets
                    WHERE workspace_id = $1 AND id = $2 AND deleted_at IS NULL
                    """,
                    workspace_id,
                    media_asset_id,
                )
                if asset is None:
                    raise RuntimeError(f"Reference media asset {media_asset_id} not found")

                await conn.execute(
                    """
                    UPDATE voice_jobs
                    SET status = 'running', started_at = COALESCE(started_at, NOW())
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    voice_job_id,
                )

        source_key = str(asset["storage_key"])
        ref_key = f"workspaces/{workspace_id}/agents/{agent_id}/voice/profiles/{profile_id}/ref.wav"

        with tempfile.TemporaryDirectory(prefix="paw_vprep_") as tmpdir:
            tmp_path = Path(tmpdir)
            local_in = tmp_path / f"in{Path(source_key).suffix or '.wav'}"
            local_out = tmp_path / "ref.wav"

            await ctx.heartbeat({"stage": "downloading_reference"})
            await asyncio.to_thread(
                self._clients.s3.download_file, self._s3_bucket, source_key, str(local_in)
            )
            await ctx.heartbeat({"stage": "normalizing_audio"})
            duration_ms = await asyncio.to_thread(_normalize_ref_audio_sync, local_in, local_out)
            await asyncio.to_thread(
                self._clients.s3.upload_file,
                str(local_out),
                self._s3_bucket,
                ref_key,
                ExtraArgs={"ContentType": "audio/wav"},
            )

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(workspace_id)
                )
                await conn.execute(
                    """
                    UPDATE voice_profiles
                    SET status = 'ready', storage_key = $3, sample_rate_hz = 24000,
                        duration_ms = $4, updated_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    profile_id,
                    ref_key,
                    duration_ms,
                )
                await conn.execute(
                    """
                    UPDATE voice_jobs
                    SET status = 'completed', output_storage_key = $3, duration_ms = $4, completed_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    voice_job_id,
                    ref_key,
                    duration_ms,
                )
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, 'voice.profile_ready', 'voice_profile', $2, $3, $4::jsonb)
                    """,
                    workspace_id,
                    str(profile_id),
                    ctx.correlation_id,
                    json.dumps({"duration_ms": duration_ms, "storage_key": ref_key}),
                )

        return {"status": "completed", "storage_key": ref_key, "duration_ms": duration_ms}


class VoiceSynthesizeHandler:
    """Consent-verified TTS synthesis worker handler (IndicF5 / Chatterbox / stub)."""

    job_type = "voice.synthesize"

    def __init__(
        self,
        clients: WorkerClients,
        s3_bucket: str,
        settings: WorkerSettings | None = None,
        adapter_override: TTSAdapterProtocol | None = None,
    ) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket
        self._settings = settings or get_worker_settings()
        self._adapter_override = adapter_override

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        voice_job_id = UUID(payload["voice_job_id"])
        workspace_id = UUID(payload["workspace_id"])
        agent_id = UUID(payload["agent_id"])
        profile_id = UUID(payload["voice_profile_id"])

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(workspace_id)
                )
                if not await _has_voice_consent(conn, workspace_id, agent_id):
                    await conn.execute(
                        """
                        UPDATE voice_jobs
                        SET status = 'failed', error_message = 'consent_revoked', completed_at = NOW()
                        WHERE workspace_id = $1 AND id = $2
                        """,
                        workspace_id,
                        voice_job_id,
                    )
                    logger.warning("voice_synthesize_blocked_consent", voice_job_id=str(voice_job_id))
                    return {"status": "failed", "reason": "consent_revoked"}

                job = await conn.fetchrow(
                    """
                    SELECT provider, language, input_text, style_prompt
                    FROM voice_jobs
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    voice_job_id,
                )
                profile = await conn.fetchrow(
                    """
                    SELECT storage_key, reference_text, status
                    FROM voice_profiles
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    profile_id,
                )
                if job is None or profile is None:
                    raise RuntimeError("Voice job or profile not found")
                if profile["status"] != "ready":
                    raise RuntimeError(f"Voice profile {profile_id} is not ready")

                await conn.execute(
                    """
                    UPDATE voice_jobs
                    SET status = 'running', started_at = COALESCE(started_at, NOW())
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    voice_job_id,
                )

        output_key = (
            f"workspaces/{workspace_id}/agents/{agent_id}/voice/outputs/{voice_job_id}.wav"
        )

        with tempfile.TemporaryDirectory(prefix="paw_vsynth_") as tmpdir:
            tmp_path = Path(tmpdir)
            ref_wav = tmp_path / "ref.wav"
            out_wav = tmp_path / "out.wav"

            await ctx.heartbeat({"stage": "downloading_profile_ref"})
            await asyncio.to_thread(
                self._clients.s3.download_file,
                self._s3_bucket,
                str(profile["storage_key"]),
                str(ref_wav),
            )

            adapter = self._adapter_override or select_tts_adapter(
                self._settings,
                language=str(job["language"]),
                input_text=str(job["input_text"]),
                requested_provider=str(job["provider"]),
                style_prompt=job["style_prompt"],
            )

            await ctx.heartbeat({"stage": "synthesizing"})
            result = await adapter.synthesize(
                VoiceSynthesizeRequest(
                    text=str(job["input_text"]),
                    language=str(job["language"]),
                    reference_wav_path=ref_wav,
                    reference_text=str(profile["reference_text"]),
                    style_prompt=job["style_prompt"],
                )
            )
            out_wav.write_bytes(result.audio_bytes_wav)

            await ctx.heartbeat({"stage": "uploading_output"})
            await asyncio.to_thread(
                self._clients.s3.upload_file,
                str(out_wav),
                self._s3_bucket,
                output_key,
                ExtraArgs={"ContentType": "audio/wav"},
            )

        async with self._clients.db_pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute("SET LOCAL ROLE paw_app")
                await conn.execute(
                    "SELECT set_config('app.current_workspace_id', $1, true)", str(workspace_id)
                )
                await conn.execute(
                    """
                    UPDATE voice_jobs
                    SET status = 'completed',
                        provider = $3,
                        output_storage_key = $4,
                        duration_ms = $5,
                        rtf = $6,
                        ttfa_ms = $7,
                        completed_at = NOW()
                    WHERE workspace_id = $1 AND id = $2
                    """,
                    workspace_id,
                    voice_job_id,
                    result.provider,
                    output_key,
                    result.duration_ms,
                    result.rtf,
                    result.ttfa_ms,
                )
                await conn.execute(
                    """
                    INSERT INTO audit_logs (
                        workspace_id, actor_user_id, action, resource_type, resource_id, correlation_id, metadata
                    )
                    VALUES ($1, NULL, 'voice.synthesized', 'voice_job', $2, $3, $4::jsonb)
                    """,
                    workspace_id,
                    str(voice_job_id),
                    ctx.correlation_id,
                    json.dumps(
                        {
                            "provider": result.provider,
                            "duration_ms": result.duration_ms,
                            "rtf": result.rtf,
                            "ttfa_ms": result.ttfa_ms,
                        }
                    ),
                )

        return {
            "status": "completed",
            "output_storage_key": output_key,
            "duration_ms": result.duration_ms,
            "rtf": result.rtf,
            "ttfa_ms": result.ttfa_ms,
        }


class VoiceEvaluateMOSHandler:
    """Async post-turn MOS evaluation job (`voice.evaluate_mos`) persisting scores under RLS."""

    job_type = "voice.evaluate_mos"

    def __init__(
        self,
        clients: WorkerClients,
        s3_bucket: str,
        settings: WorkerSettings | None = None,
    ) -> None:
        self._clients = clients
        self._s3_bucket = s3_bucket
        self._settings = settings or get_worker_settings()

    async def handle(self, ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
        if self._clients.db_pool is None:
            raise RuntimeError("Worker db_pool is not initialized")

        from worker.voice.mos_eval import MOSEvaluator, persist_mos_scores

        workspace_id = UUID(payload["workspace_id"])
        turn_id = UUID(payload["turn_id"])
        language = str(payload.get("language", "en"))
        wav_key = payload.get("wav_storage_key") or payload.get("reference_storage_key")

        wav_bytes = b""
        if wav_key and self._clients.s3 is not None:
            with tempfile.NamedTemporaryFile(suffix=".wav") as tmp:
                await asyncio.to_thread(
                    self._clients.s3.download_file,
                    self._s3_bucket,
                    str(wav_key),
                    tmp.name,
                )
                wav_bytes = Path(tmp.name).read_bytes()
        else:
            from worker.voice.adapters import _build_pcm_wav

            wav_bytes = await asyncio.to_thread(_build_pcm_wav, 0.5, 24000)

        evaluator = MOSEvaluator(enabled=self._settings.MOS_EVAL_ENABLED)
        scores = await asyncio.to_thread(evaluator.evaluate, wav_bytes, language)
        await persist_mos_scores(self._clients.db_pool, workspace_id, turn_id, scores)
        logger.info(
            "voice_mos_evaluated",
            turn_id=str(turn_id),
            language=language,
            dnsmos_ovrl=scores.dnsmos_ovrl,
        )
        return {
            "status": "completed",
            "mos_indic": scores.mos_indic,
            "mos_utmos": scores.mos_utmos,
            "dnsmos_ovrl": scores.dnsmos_ovrl,
        }
