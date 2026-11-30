import os

import asyncpg
import pytest

from app.core.migrations import apply_migrations
from app.modules.memory.evals import RagEvalRunner

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
)


@pytest.mark.asyncio
async def test_rag_eval_suite_meets_all_phase3_thresholds() -> None:
    try:
        pool = await asyncpg.create_pool(dsn=TEST_DATABASE_URL, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable at {TEST_DATABASE_URL}: {exc}")

    try:
        await apply_migrations(pool)
        summary = await RagEvalRunner().run(pool)

        assert summary.permission_violations == 0, f"Permission leaks: {summary.failures}"
        assert summary.recall_at_5 >= 0.85, f"Recall@5 {summary.recall_at_5} < 0.85 ({summary.failures})"
        assert summary.source_correctness >= 0.95, f"Source correctness {summary.source_correctness} < 0.95"
        assert summary.unsupported_claim_rate <= 0.02, (
            f"Unsupported claim rate {summary.unsupported_claim_rate} > 0.02 ({summary.failures})"
        )
        assert summary.unknown_accuracy >= 0.95, f"Unknown accuracy {summary.unknown_accuracy} < 0.95"
        assert summary.passed is True
    finally:
        await pool.close()
