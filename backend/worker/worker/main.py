import asyncio
import signal

from worker.asr import create_transcriber
from worker.avatar.vrm import create_vrm_builder
from worker.core.clients import close_worker_clients, create_worker_clients
from worker.core.config import get_worker_settings
from worker.core.logging import configure_logging, get_logger
from worker.jobs.avatar import AvatarReconstructHandler
from worker.jobs.deletion import CascadeDeleteHandler
from worker.jobs.media import MediaIngestHandler
from worker.jobs.memory import MemoryExtractAndIndexHandler, create_worker_embedding_provider
from worker.jobs.ping import SystemPingHandler
from worker.jobs.voice import (
    VoiceEvaluateMOSHandler,
    VoiceProfilePrepareHandler,
    VoiceSynthesizeHandler,
)
from worker.workflows.redis_queue import RedisStreamWorker


async def main() -> None:
    """Start the worker runtime and process queued jobs."""
    settings = get_worker_settings()
    configure_logging(settings.LOG_LEVEL)
    logger = get_logger(__name__)

    clients = await create_worker_clients(settings)
    worker = RedisStreamWorker(
        redis=clients.redis,
        stream_key=settings.JOB_STREAM_KEY,
        consumer_group=settings.JOB_CONSUMER_GROUP,
        consumer_name=settings.WORKER_CONSUMER_NAME,
    )
    worker.register(SystemPingHandler())
    worker.register(CascadeDeleteHandler(clients=clients, s3_bucket=settings.S3_BUCKET))
    worker.register(
        MediaIngestHandler(
            clients=clients,
            s3_bucket=settings.S3_BUCKET,
            max_keyframes=settings.MAX_KEYFRAMES_PER_VIDEO,
            transcriber=create_transcriber(settings),
        )
    )
    worker.register(
        MemoryExtractAndIndexHandler(
            clients=clients,
            embedder=create_worker_embedding_provider(settings),
        )
    )
    worker.register(
        AvatarReconstructHandler(
            clients=clients,
            s3_bucket=settings.S3_BUCKET,
            vrm_builder=create_vrm_builder(
                backend=settings.VRM_BUILDER_BACKEND,
                blender_bin=settings.BLENDER_BIN,
                base_blend_path=settings.VRM_BASE_BLEND_PATH,
            ),
            default_portrait_path=settings.DEFAULT_AVATAR_PORTRAIT_PATH,
        )
    )
    worker.register(VoiceProfilePrepareHandler(clients=clients, s3_bucket=settings.S3_BUCKET))
    worker.register(
        VoiceSynthesizeHandler(clients=clients, s3_bucket=settings.S3_BUCKET, settings=settings)
    )
    worker.register(
        VoiceEvaluateMOSHandler(clients=clients, s3_bucket=settings.S3_BUCKET, settings=settings)
    )

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, worker.request_stop)

    logger.info("worker_starting", environment=settings.ENVIRONMENT)
    try:
        await worker.run()
    finally:
        await close_worker_clients(clients)
        logger.info("worker_stopped")


if __name__ == "__main__":
    asyncio.run(main())
