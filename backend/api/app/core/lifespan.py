from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core.clients import close_clients, create_clients
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.migrations import apply_migrations


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Manage FastAPI startup and shutdown lifecycle."""
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    logger = get_logger(__name__)

    logger.info("api_starting", environment=settings.ENVIRONMENT)
    app.state.clients = await create_clients(settings)
    if app.state.clients.db_pool is not None:
        try:
            await apply_migrations(app.state.clients.db_pool)
        except Exception as exc:
            logger.warning("startup_migrations_deferred", error=str(exc))
    logger.info("api_started")

    try:
        yield
    finally:
        logger.info("api_stopping")
        await close_clients(app.state.clients)
        logger.info("api_stopped")
