"""Regressions for the third review of R18-10 and R18-12."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_run_api_r18_09 import BASE as EV
from test_evaluation_run_api_r18_09 import _world
from test_quality_gate_service_account import client  # noqa: F401  (fixture)

from app.core.config import settings
from app.domains.evaluations.services import source_access
from app.rate_limit import RateLimitScope
from app.rate_limit import dependencies as limits
from app.workers import evaluation_tasks
from app.workers.evaluation import agent_task
from tests.evaluation_pinned_support import _items, _start

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]


async def _rerun(client: AsyncClient, world: Any) -> str:
    again = await client.post(f"{EV}/runs/{world.run_id}/rerun", headers=world.owner)
    assert again.status_code == 202, again.text
    new_id = str(again.json()["evaluation_run_id"])
    await _start(new_id)
    return new_id


async def test_a_gate_run_reports_the_paired_interval(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch, questions=[f"q{i}" for i in range(12)])
    await _start(world.run_id)
    new_id = await _rerun(client, world)
    gate = await client.post(
        "/api/v1/quality-gates",
        headers=world.owner,
        json={
            "name": "release",
            "thresholds": {"regression_delta_max": 0.05},
            "baseline_evaluation_run_id": world.run_id,
        },
    )
    assert gate.status_code == 201, gate.text

    outcome = await client.post(
        f"/api/v1/quality-gates/{gate.json()['quality_gate_id']}/runs",
        headers=world.owner,
        json={"evaluation_run_id": new_id},
    )

    assert outcome.status_code == 201, outcome.text
    report = await client.get(
        f"/api/v1/quality-gates/runs/{outcome.json()['gate_run_id']}/report", headers=world.owner
    )
    assert report.status_code == 200, report.text
    intervals = [
        delta["paired_ci"] for delta in report.json()["baseline_comparison"] if delta["paired_ci"]
    ]
    assert intervals and set(intervals[0]) == {"low", "high", "level"}


async def test_the_change_filter_of_the_changed_questions_is_applied(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 1.0)
    retrieval = evaluation_tasks._query_retrieval_service
    retrieval.script = {"q1": [ValueError("boom")]}
    await _start(world.run_id)
    retrieval.script = {"q2": [ValueError("boom")]}
    new_id = await _rerun(client, world)
    url = f"{EV}/runs/{new_id}/comparison/items?reference_run_id={world.run_id}"

    async def changes(query: str) -> list[tuple[str, str]]:
        response = await client.get(url + query, headers=world.owner)
        assert response.status_code == 200, response.text
        return sorted((i["question"], i["change"]) for i in response.json()["items"])

    assert await changes("") == [("q1", "fixed"), ("q2", "regressed")]
    assert await changes("&change=fixed") == [("q1", "fixed")]
    assert await changes("&change=regressed&limit=1") == [("q2", "regressed")]


async def test_the_run_detail_counts_what_retry_would_queue(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    asked = await client.post(f"{EV}/runs/{world.run_id}/cancel", headers=world.owner)
    assert asked.status_code == 200, asked.text
    detail = (await client.get(f"{EV}/runs/{world.run_id}", headers=world.owner)).json()
    skipped = [i for i in await _items(db_session, world.run_id) if i.status == "skipped"]
    assert detail["progress"]["items_errored"] == 0
    assert detail["progress"]["items_retryable"] == len(skipped)

    monkeypatch.setattr(settings, "evaluation_max_error_rate", 1.0)
    evaluation_tasks._query_retrieval_service.script = {"q1": [ValueError("boom")]}
    new_id = await _rerun(client, world)
    detail = (await client.get(f"{EV}/runs/{new_id}", headers=world.owner)).json()
    assert detail["progress"]["items_retryable"] == 1


async def test_comparison_reads_have_their_own_rate_limit(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)
    used: list[RateLimitScope] = []

    async def record(scope: RateLimitScope, *args: Any, **kwargs: Any) -> None:
        used.append(scope)

    monkeypatch.setattr(limits, "_consume", record)
    base = f"{EV}/runs/{world.run_id}"
    for path in ("comparison", "comparison/items", "items?changed=any"):
        await client.get(f"{base}/{path}", headers=world.owner)
    assert used == [RateLimitScope.evaluation_read] * 3


def test_access_checks_read_the_pipeline_value_the_agent_worker_writes() -> None:
    ctx = SimpleNamespace(run_config=SimpleNamespace(metric_options={}))
    question = SimpleNamespace(
        id=uuid4(),
        question="q",
        expected_answer=None,
        expected_document_id=None,
        expected_page_number=None,
    )
    written = agent_task._failed(ctx, question, "agent_error", 0.0).details  # type: ignore[arg-type]
    assert written["pipeline"] == source_access.PIPELINE_AGENT
