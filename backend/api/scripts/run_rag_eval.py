import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

import asyncpg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.migrations import apply_migrations
from app.modules.agent.runtime import OpenAICompatibleLLMProvider
from app.modules.memory.evals import RagEvalRunner


async def _main(live_llm: bool, output_path: Path) -> int:
    settings = get_settings()
    dsn = os.getenv(
        "TEST_DATABASE_URL",
        "postgresql://paw:paw_dev_password@localhost:5433/personal_ai_world",
    )
    pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=4)
    try:
        await apply_migrations(pool)
        provider = OpenAICompatibleLLMProvider(settings) if live_llm and settings.LLM_API_KEY else None
        summary = await RagEvalRunner(llm_provider=provider).run(pool)
    finally:
        await pool.close()

    output_path.write_text(json.dumps(summary.to_dict(), indent=2), encoding="utf-8")

    print("\n| Metric | Score | Target | Status |")
    print("|---|---|---|---|")
    print(f"| Recall@5 | {summary.recall_at_5:.4f} | >= 0.85 | {'PASS' if summary.recall_at_5 >= 0.85 else 'FAIL'} |")
    print(f"| Source Correctness | {summary.source_correctness:.4f} | >= 0.95 | {'PASS' if summary.source_correctness >= 0.95 else 'FAIL'} |")
    print(f"| Unsupported Claim Rate | {summary.unsupported_claim_rate:.4f} | <= 0.02 | {'PASS' if summary.unsupported_claim_rate <= 0.02 else 'FAIL'} |")
    print(f"| Unknown-Answer Accuracy | {summary.unknown_accuracy:.4f} | >= 0.95 | {'PASS' if summary.unknown_accuracy >= 0.95 else 'FAIL'} |")
    print(f"| Permission Violations | {summary.permission_violations} | == 0 | {'PASS' if summary.permission_violations == 0 else 'FAIL'} |")
    print(f"| p95 Retrieval Latency | {summary.p95_retrieval_latency_ms} ms | - | INFO |\n")

    if summary.failures:
        print("Failures:", summary.failures)
    return 0 if summary.passed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live-llm", action="store_true", help="Use configured OpenAI-compatible LLM")
    parser.add_argument(
        "--out",
        default="rag_eval_report.json",
        help="Path to write JSON report",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_main(args.live_llm, Path(args.out))))
