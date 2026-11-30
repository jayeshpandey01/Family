import asyncio
from pathlib import Path

import asyncpg

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)
MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


async def apply_migrations(pool: asyncpg.Pool, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply pending versioned SQL migrations idempotently using an advisory lock."""
    applied_now: list[str] = []
    sql_files = sorted(migrations_dir.glob("*.sql"))
    if not sql_files:
        return applied_now

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(74829103)")
        await conn.execute(
            """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version TEXT PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                )
                """
        )
        existing = {
            row["version"]
            for row in await conn.fetch("SELECT version FROM schema_migrations")
        }

        for sql_file in sql_files:
            version = sql_file.stem
            if version in existing:
                continue
            sql = sql_file.read_text(encoding="utf-8")
            await conn.execute(sql)
            await conn.execute(
                "INSERT INTO schema_migrations (version) VALUES ($1)",
                version,
            )
            applied_now.append(version)
            logger.info("migration_applied", version=version)

    return applied_now


async def _cli_main() -> None:
    settings = get_settings()
    pool = await asyncpg.create_pool(dsn=settings.DATABASE_URL, min_size=1, max_size=2)
    try:
        applied = await apply_migrations(pool)
        logger.info("migrations_complete", applied=applied)
    finally:
        await pool.close()


if __name__ == "__main__":
    asyncio.run(_cli_main())
