"""Regressions for the second review of R18-06..11."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_run_api_r18_09 import BASE as EV
from test_evaluation_run_api_r18_09 import _world
from test_evaluation_schedules_r18_11 import _row, _scheduled
from test_quality_gate_service_account import client  # noqa: F401  (fixture)

from app.application.evaluations import schedule_reports
from app.application.evaluations.schedules import checked_next_run
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.evaluations.comparison.targets import matching_target
from app.domains.evaluations.executors.types import PIPELINE_AGENT
from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.repositories.comparison import ComparisonRepository
from app.domains.evaluations.services import run_comparison
from app.domains.evaluations.services.schedule_times import minimum_gap_minutes, parse_cron
from app.domains.evaluations.services.source_access import SourceAccess
from app.domains.quality_gates.schemas.quality_gates import QualityGateThresholds
from app.domains.quality_gates.services.dataset_rules import REFUSAL_SKIPPED, gate_refusal_reason
from app.interfaces.http import evaluation_access
from app.models.enums import EvaluationRunOutcome, EvaluationRunStatus
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.quotas import OrgQuotaPolicy
from app.rate_limit import dependencies as limits
from app.workers import evaluation_tasks
from app.workers.evaluation.engine.finalize import decide_final
from tests.evaluation_pinned_support import _items, _run, _start

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]


async def _notes(session: AsyncSession, org_id: UUID) -> list[Notification]:
    rows = await session.execute(select(Notification).where(Notification.organization_id == org_id))
    return list(rows.scalars().all())


async def test_retry_of_a_stopped_run_covers_the_skipped_items(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    retrieval = evaluation_tasks._query_retrieval_service
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 0.4)

    async def boom(query: Any) -> None:
        raise ValueError("boom")

    retrieval.on_call = boom
    await _start(world.run_id)
    first = [item.status for item in await _items(db_session, world.run_id)]
    assert "skipped" in first and "errored" in first
    retrieval.on_call = None
    response = await client.post(f"{EV}/runs/{world.run_id}/retry", headers=world.owner)
    assert response.status_code == 202, response.text
    await _start(world.run_id)
    items = await _items(db_session, world.run_id)
    for item in items:
        await db_session.refresh(item)
    assert [item.status for item in items] == ["scored"] * 3
    assert (await _run(db_session, world.run_id)).outcome == "passed"


async def test_a_run_with_skipped_items_never_passes(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert decide_final(stop=None, scored=2, errored=0, unmeasured=1) == (
        EvaluationRunStatus.failed,
        EvaluationRunOutcome.failed,
        "items_skipped",
    )
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)
    run = await _run(db_session, world.run_id)
    summary = dict(run.config["metrics_summary"])
    items = {"scored": 2, "errored": 0, "skipped": 1, "reference_missing": 0}
    run.config = {**run.config, "metrics_summary": {**summary, "run": {"items": items}}}
    await db_session.commit()
    thresholds = QualityGateThresholds(retrieval_hit_rate_min=0.5)
    reason = gate_refusal_reason(dict(run.config), thresholds, status="completed")
    assert reason == REFUSAL_SKIPPED
    pin = await client.put(
        f"/api/v1/evaluation-sets/{world.set_id}/reference-run",
        headers=world.owner,
        json={"run_id": world.run_id},
    )
    assert pin.status_code >= 400 and "skipped items" in pin.text


async def test_a_full_quota_skips_the_tick_and_tells_the_owner_once(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    quota = {"hard_limit": 0, "soft_limit": 0, "reset_window": "per_day"}
    db_session.add(OrgQuotaPolicy(organization_id=world.org_id, limits={"evaluations": quota}))
    await db_session.commit()
    await poll(later)
    row = await _row(db_session, schedule_id)
    assert (row.last_error_code, row.enabled) == ("quota_exceeded", True)
    assert row.next_run_at is not None
    await poll(later + timedelta(days=1))
    assert [n.title for n in await _notes(db_session, world.org_id)] == [
        "Scheduled evaluation did not start"
    ]


async def test_a_disabled_schedule_tells_the_owner(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    row = await _row(db_session, schedule_id)
    row.config = {"top_k": 0}
    await db_session.commit()
    await poll(later)
    notes = await _notes(db_session, world.org_id)
    assert [(n.title, n.user_id) for n in notes] == [("Schedule disabled", row.owner_id)]


async def test_a_read_only_organization_starts_and_reports_nothing(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    await db_session.execute(
        update(Organization)
        .where(Organization.id == world.org_id)
        .values(lifecycle_state="read_only")
    )
    await repository.patch(
        db_session,
        organization_id=world.org_id,
        schedule_id=UUID(schedule_id),
        values={"notify_run_id": UUID(world.run_id)},
    )
    await db_session.commit()
    counts = await poll(later)
    assert (counts["due"], counts["reported"], world.enqueued) == (0, 0, [])
    assert (await _row(db_session, schedule_id)).notify_run_id is not None


class _Crash(BaseException):
    """The worker dies: nothing after it runs, no handler catches it."""


async def test_the_schedule_learns_the_run_in_the_runs_transaction(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)

    async def die(*args: Any, **kwargs: Any) -> None:
        raise _Crash

    monkeypatch.setattr("app.application.evaluations.run_creation.enqueue", die)
    with pytest.raises(_Crash):
        await poll(later)
    await db_session.rollback()
    row = await _row(db_session, schedule_id)
    assert row.last_run_id is not None and row.notify_run_id == row.last_run_id
    run = await _run(db_session, str(row.last_run_id))
    # Recovery re-enqueues with this user, so a lost message keeps the owner's permissions.
    assert run.config["engine_state"]["user_id"] == str(row.owner_id)


async def test_an_api_run_stores_its_submitter_before_any_worker(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    await _start(world.run_id)
    started = await client.post(
        f"{EV}/run", headers=world.owner, json={"evaluation_set_id": world.set_id, "config": {}}
    )
    assert started.status_code == 202, started.text
    run = await _run(db_session, started.json()["evaluation_run_id"])
    assert run.config["engine_state"]["user_id"]


async def test_the_report_claim_is_committed_first_and_returned_on_failure(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, schedule_id, poll, later = await _scheduled(client, db_session, monkeypatch)
    await poll(later)
    run_id = (await _row(db_session, schedule_id)).notify_run_id
    run = await _run(db_session, str(run_id))
    run.status = "completed"
    await db_session.commit()
    seen: list[UUID | None] = []

    async def compare(session: AsyncSession, **kwargs: Any) -> dict[str, Any]:
        await session.rollback()  # an uncommitted claim would come back
        seen.append((await _row(session, schedule_id)).notify_run_id)
        raise RuntimeError("boom")

    monkeypatch.setattr(schedule_reports, "compare_runs", compare)
    counts = await poll(later + timedelta(minutes=1))
    assert seen == [None] and counts["errors"] == 1
    assert (await _row(db_session, schedule_id)).notify_run_id == run_id


async def test_rerun_repeats_the_unpriced_model_check(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)
    run = await _run(db_session, world.run_id)
    run.config = {**run.config, "max_cost_usd": 1.0}
    await db_session.commit()
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", None)
    response = await client.post(f"{EV}/runs/{world.run_id}/rerun", headers=world.owner)
    assert response.json()["error"]["code"] == "cost_limit_unpriced_model", response.text
    assert world.enqueued == []


async def test_comparisons_are_rate_limited(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)

    async def limited(*args: Any, **kwargs: Any) -> None:
        raise HTTPException(status_code=429, detail="slow down")

    monkeypatch.setattr(limits, "_consume", limited)
    base = f"{EV}/runs/{world.run_id}"
    for path in ("comparison", "comparison/items", "items?changed=any"):
        assert (await client.get(f"{base}/{path}", headers=world.owner)).status_code == 429, path
    assert (await client.get(f"{base}/items", headers=world.owner)).status_code == 200


async def test_the_minimum_gap_looks_across_days(monkeypatch: pytest.MonkeyPatch) -> None:
    assert minimum_gap_minutes(parse_cron("0 0 * * 1")) == 10080
    assert minimum_gap_minutes(parse_cron("0 0 * * 1,2")) == 1440
    assert minimum_gap_minutes(parse_cron("0,30 0 * * 1")) == 30
    assert minimum_gap_minutes(parse_cron("0 0 29 2 mon")) >= 10080
    monkeypatch.setattr(settings, "evaluation_schedule_min_interval_minutes", 2880)
    assert checked_next_run("0 0 * * 1", "UTC")
    with pytest.raises(HTTPException):
        checked_next_run("0 0 * * *", "UTC")


def test_agent_answers_are_withheld_without_the_document_bypass() -> None:
    cited = uuid4()
    details = {
        "pipeline": PIPELINE_AGENT,
        "tools_called": ["read_document"],
        "citations": [{"document_id": str(cited)}],
    }

    def access(role: str) -> SourceAccess:
        principal = AuthenticatedPrincipal(
            user_id=str(uuid4()), organization_id=str(uuid4()), roles=[role], auth_provider="test"
        )
        return SourceAccess(principal, {cited})

    assert access("viewer").answer_restricted(details)
    assert access("viewer").answer_restricted({**details, "citations": [], "not_found": True})
    assert not access("owner").answer_restricted(details)
    rag = {"pipeline": "legacy_rag", "citations": [{"document_id": str(cited)}]}
    assert not access("viewer").answer_restricted(rag)


def test_targets_match_by_configuration_then_label() -> None:
    a = {"label": "A", "chunking_strategy": "fixed"}
    b = {"label": "B", "chunking_strategy": "semantic"}
    both = {"comparison_targets": [a, b]}
    swapped = {"comparison_targets": [b, a]}
    assert [matching_target(both, swapped, i) for i in (0, 1)] == [1, 0]
    renamed = {"comparison_targets": [{**b, "label": "x"}, {**a, "label": "y"}]}
    assert matching_target(both, renamed, 0) == 1
    changed = {"comparison_targets": [{**b, "profile_version": "2"}, {**a, "profile_version": "2"}]}
    assert matching_target(both, changed, 0) == 1
    assert matching_target(both, {"comparison_targets": [b]}, 0) is None
    assert matching_target(both, swapped, 5) is None
    # One target on each side is the same slot, whatever changed.
    assert matching_target({"run_name": "new", "chunking_strategy": "x"}, {}, 0) == 0


async def test_a_comparison_reads_the_same_target_of_the_reference(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)
    again = await client.post(f"{EV}/runs/{world.run_id}/rerun", headers=world.owner)
    new_id = again.json()["evaluation_run_id"]
    await _start(new_id)
    a, b = {"label": "A", "chunking_strategy": "a"}, {"label": "B", "chunking_strategy": "b"}
    for run_id, targets in ((world.run_id, [b, a]), (new_id, [a, b])):
        run = await _run(db_session, run_id)
        run.config = {**run.config, "comparison_targets": targets}
    await db_session.commit()
    loaded: list[tuple[UUID, int]] = []
    load = ComparisonRepository.load

    async def recording(self: ComparisonRepository, session: AsyncSession, **kwargs: Any) -> Any:
        loaded.append((kwargs["run_id"], kwargs["target_index"]))
        return await load(self, session, **{**kwargs, "target_index": 0})

    monkeypatch.setattr(ComparisonRepository, "load", recording)
    await run_comparison.compare_runs(
        db_session,
        organization_id=world.org_id,
        run_id=UUID(new_id),
        reference_run_id=UUID(world.run_id),
    )
    assert loaded == [(UUID(new_id), 0), (UUID(world.run_id), 1)]


async def test_target_progress_counts_done_and_errored_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def counts(*args: Any, **kwargs: Any) -> list[tuple[int, str, int]]:
        return [(0, "pending", 2), (0, "errored", 1), (0, "scored", 3)]

    monkeypatch.setattr(evaluation_access._items, "target_counts", counts)
    progress = await evaluation_access.target_progress(
        db_session, organization_id=uuid4(), run_id=uuid4()
    )
    assert [(t.items_total, t.items_done, t.items_errored) for t in progress] == [(6, 4, 1)]


async def test_a_comparison_needs_the_items_of_the_reference_target(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    await _start(world.run_id)
    again = await client.post(f"{EV}/runs/{world.run_id}/rerun", headers=world.owner)
    new_id = again.json()["evaluation_run_id"]
    await _start(new_id)
    load = ComparisonRepository.load

    async def gone(self: ComparisonRepository, session: AsyncSession, **kwargs: Any) -> Any:
        if kwargs["run_id"] == UUID(world.run_id):
            return None
        return await load(self, session, **kwargs)

    monkeypatch.setattr(ComparisonRepository, "load", gone)
    with pytest.raises(run_comparison.ComparisonNotFoundError):
        await run_comparison.compare_runs(
            db_session,
            organization_id=world.org_id,
            run_id=UUID(new_id),
            reference_run_id=UUID(world.run_id),
        )
