"""Scale baseline of the run engine v2 (R18-12).

Skipped unless ``EVALUATION_SCALE_BASELINE=1``: it measures, it does not guard. It drives one
run of many questions against several targets with fake providers and prints the duration and
peak memory; ``docs/12_EVALUATION_AND_MONITORING.md`` records the figures and conditions.
"""

from __future__ import annotations

import os
import resource
import sys
from time import perf_counter
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.evaluation import EvaluationRunItem
from tests.evaluation_engine_support import make_env, seed
from tests.evaluation_pinned_support import _run, _start
from tests.test_evaluation_engine_v2_targets_r18_02 import _targets, _wire_corpus

QUESTIONS = int(os.environ.get("EVALUATION_SCALE_QUESTIONS", "1600"))


def _three_targets() -> list[dict[str, Any]]:
    first = _targets()[0]
    return [{**first, "label": label, "chunking_profile_id": f"profile-{label}"} for label in "abc"]


def _peak_mb() -> float:
    # Bytes on macOS, kilobytes on Linux.
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / divisor


@pytest.mark.asyncio
@pytest.mark.timeout(280)
@pytest.mark.skipif(
    os.environ.get("EVALUATION_SCALE_BASELINE") != "1", reason="measurement, run on demand"
)
async def test_a_large_run_with_several_targets(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    questions = [f"question {index}" for index in range(QUESTIONS)]
    run_id, _, doc_id, chunk_id = await seed(
        db_session, questions, config={"comparison_targets": _three_targets(), "run_engine": "v2"}
    )
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    _wire_corpus(monkeypatch)
    monkeypatch.setattr("app.core.config.settings.evaluation_batch_size", 10)

    before, started = _peak_mb(), perf_counter()
    deliveries = 0
    result: dict[str, object] = {}
    while result.get("status") != "completed":
        result = await _start(run_id)
        deliveries += 1
        assert deliveries < 100, result
    seconds = perf_counter() - started

    items = await db_session.scalar(select(func.count()).select_from(EvaluationRunItem))
    assert (await _run(db_session, run_id)).outcome == "passed"
    assert items == QUESTIONS * len(_three_targets())
    print(
        f"BASELINE items={items} targets={len(_three_targets())} seconds={seconds:.1f} "
        f"deliveries={deliveries} enqueued={len(env.enqueued)} "
        f"peak_rss_mb_before={before:.0f} peak_rss_mb_after={_peak_mb():.0f}"
    )
