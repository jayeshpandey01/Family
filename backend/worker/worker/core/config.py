import socket
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class WorkerSettings(BaseSettings):
    """Worker configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENVIRONMENT: str = "development"
    LOG_LEVEL: str = "INFO"

    DATABASE_URL: str = "postgresql://paw:paw_dev_password@postgres:5432/personal_ai_world"
    REDIS_URL: str = "redis://redis:6379/0"
    JOB_STREAM_KEY: str = "paw:jobs"
    JOB_CONSUMER_GROUP: str = "paw-workers"
    WORKER_CONSUMER_NAME: str = f"worker-{socket.gethostname()}"

    S3_ENDPOINT: str = "http://minio:9000"
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "personal-ai-world-dev"
    S3_REGION: str = "us-east-1"

    MAX_KEYFRAMES_PER_VIDEO: int = 60
    ASR_BACKEND: str = "stub"
    WHISPER_MODEL_SIZE: str = "large-v3-turbo"
    WHISPER_DEVICE: str = "auto"
    WHISPER_COMPUTE_TYPE: str = "int8"
    WHISPER_VAD_FILTER: bool = True
    WHISPER_BEAM_SIZE: int = 5

    TTS_BACKEND: str = "stub"
    INDICF5_MODEL_ID: str = "ai4bharat/IndicF5"
    CHATTERBOX_VARIANT: str = "turbo"
    VOICE_DEVICE: str = "auto"

    LLM_PROVIDER: str = "stub"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    MOS_EVAL_ENABLED: bool = False

    VRM_BUILDER_BACKEND: str = "stub"  # "stub" | "blender"
    BLENDER_BIN: str = "blender"
    VRM_BASE_BLEND_PATH: str = "/app/assets/base_humanoid_vrm1.blend"
    DEFAULT_AVATAR_PORTRAIT_PATH: str = "/app/assets/default_avatar_portrait.jpg"


@lru_cache
def get_worker_settings() -> WorkerSettings:
    """Return cached worker settings."""
    return WorkerSettings()
