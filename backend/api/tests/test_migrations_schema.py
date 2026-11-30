import os
from pathlib import Path

import asyncpg
import pytest

from app.core.migrations import apply_migrations

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)

EXPECTED_TABLES = {
    "workspaces",
    "users",
    "memberships",
    "agents",
    "agent_consents",
    "relationships",
    "media_assets",
    "audit_logs",
}


async def _connect_or_skip() -> asyncpg.Connection:
    try:
        return await asyncpg.connect(dsn=TEST_DATABASE_URL, timeout=2.0)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable at {TEST_DATABASE_URL}: {exc}")


@pytest.mark.asyncio
async def test_migrations_create_all_eight_tables_and_rls() -> None:
    conn = await _connect_or_skip()
    await conn.close()

    pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=2)
    try:
        migrations_dir = Path(__file__).resolve().parents[1] / "migrations"
        await apply_migrations(pool, migrations_dir=migrations_dir)

        async with pool.acquire() as c:
            rows = await c.fetch(
                """
                SELECT tablename, rowsecurity
                FROM pg_tables
                WHERE schemaname = 'public'
                """
            )
            table_map = {r["tablename"]: r["rowsecurity"] for r in rows}
            assert EXPECTED_TABLES.issubset(set(table_map.keys()))
            for tbl in EXPECTED_TABLES - {"users"}:
                assert table_map[tbl] is True, f"RLS not enabled on {tbl}"

            idx_names = {
                r["indexname"]
                for r in await c.fetch(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = 'public'"
                )
            }
            assert "idx_agent_consents_lookup" in idx_names
            assert "idx_media_assets_lookup" in idx_names
            assert "idx_audit_logs_workspace_created" in idx_names
    finally:
        await pool.close()
