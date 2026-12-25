"""Detection quality on the synthetic replay set (1.9.0, R19-11).

The replay runs through the outbox, the ingest, and the engine, and has to give exactly the
recorded result, right and wrong answers alike. A detector change that moves a number is then
visible in review. After such a change, record the result again and read the difference::

    AI_REPLAY_REWRITE=1 pytest tests/test_ai_replay_r19_11.py

That also tries every candidate threshold on ``dev``. ``test`` is only ever reported.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, topic_matching
from app.clients import redis_client as redis_module
from app.core.config import settings
from app.models.ai_security import DetectorKey
from tests.ai_content_support import PipelineRedis, RecordedChat, fake_models
from tests.ai_replay.replay import (
    CANDIDATES,
    DETECTORS,
    WordVectors,
    f1,
    grid,
    measure,
    scenarios,
    word_rule,
)

BASELINE = Path(__file__).parents[2] / "docs/roadmap/V1_9_0_DETECTION_BASELINE.json"
REWRITE = os.environ.get("AI_REPLAY_REWRITE") == "1"


@pytest.fixture(autouse=True)
def _models(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    fake_models(monkeypatch, embeddings=WordVectors(), chat=RecordedChat(reply=word_rule))
    monkeypatch.setattr(redis_module, "redis_client", PipelineRedis())
    monkeypatch.setattr(settings, "redis_cache_url", None)
    monkeypatch.setattr(settings, "cache_enabled", True)
    gate.forget_all()
    yield
    gate.forget_all()
    topic_matching.forget_references()


def _record(detector: str, result: dict[str, Any]) -> None:
    known = json.loads(BASELINE.read_text()) if BASELINE.exists() else {}
    known[detector] = result
    ordered = {name: known[name] for name in DETECTORS if name in known}
    BASELINE.write_text(json.dumps(ordered, indent=2, ensure_ascii=False) + "\n")


async def _sweep(session: AsyncSession, detector: str) -> list[dict[str, Any]]:
    results = []
    for thresholds in grid(CANDIDATES[detector]) if detector in CANDIDATES else ():
        found = await measure(session, "dev", detector, thresholds)
        kept = {name: found[name] for name in ("precision", "recall")}
        results.append({"thresholds": thresholds, **kept, "f1": round(f1(found), 3)})
    return results


def test_every_detector_has_risky_and_harmless_sessions_in_both_splits() -> None:
    assert {key.value for key in DetectorKey} == set(DETECTORS)
    for detector in DETECTORS:
        names: set[str] = set()
        for split in ("dev", "test"):
            cases = scenarios(split, detector)
            assert {item.risky for item in cases} == {True, False}, (split, detector)
            assert names.isdisjoint(item.name for item in cases), (split, detector)
            names |= {item.name for item in cases}


@pytest.mark.parametrize("detector", DETECTORS)
async def test_replay_gives_the_recorded_result(db_session: AsyncSession, detector: str) -> None:
    result = {split: await measure(db_session, split, detector) for split in ("dev", "test")}
    if REWRITE:
        _record(detector, {**result, "dev_sweep": await _sweep(db_session, detector)})
    recorded = json.loads(BASELINE.read_text())[detector]
    assert result == {split: recorded[split] for split in ("dev", "test")}
