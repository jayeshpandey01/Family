from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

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

    S3_ENDPOINT: str = "http://minio:9000"
    S3_PUBLIC_ENDPOINT: str | None = None
    S3_ACCESS_KEY: str = "minioadmin"
    S3_SECRET_KEY: str = "minioadmin"
    S3_BUCKET: str = "personal-ai-world-dev"
    S3_REGION: str = "us-east-1"
    S3_AUTO_CREATE_BUCKET: bool = True

    LLM_PROVIDER: str = "stub"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_BASE_URL: str = "https://api.openai.com/v1"

    CORS_ORIGINS: list[str] = [
        "http://localhost:5173",
        "tauri://localhost",
        "capacitor://localhost",
        "http://localhost",
    ]
    AUTH_MODE: str = "dev_header"
    JWT_SECRET: str = ""
    JWT_JWKS_URL: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_AUDIENCE: str | None = None
    JWT_ISSUER: str | None = None

    TTS_SERVICE_URL: str = ""
    MOS_EVAL_ENABLED: bool = False


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
