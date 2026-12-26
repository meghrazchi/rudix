"""Run engine v2 repositories (R18-02): claims, results, cancel, tenant isolation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import (
    ClaimedItem,
    ItemSpec,
    ResultPayload,
    RunItemRepository,
)
from app.models.evaluation import EvaluationQuestion, EvaluationResult, EvaluationRun
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()
_items = RunItemRepository()


async def _row(session: AsyncSession, run_id: str | UUID) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(str(run_id))))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _setup(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, questions: list[str] | None = None
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, questions or ["q1", "q2"])
    return make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id), run_id, org_id


# --- repositories ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_claim_and_finish_are_scoped_to_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    question_ids = list((await env.session.execute(select(EvaluationQuestion.id))).scalars())
    specs = [ItemSpec(q, "h", 0) for q in question_ids]
    assert (
        await _items.create_missing(
            env.session, organization_id=org_id, run_id=UUID(run_id), specs=specs
        )
        == 2
    )
    assert (
        await _items.create_missing(
            env.session, organization_id=org_id, run_id=UUID(run_id), specs=specs
        )
        == 0
    )
    other_org = uuid4()
    assert (
        await _items.claim_pending(
            env.session, organization_id=other_org, run_id=UUID(run_id), target_index=0, limit=5
        )
        == []
    )
    assert (
        await _items.skip_pending(env.session, organization_id=other_org, run_id=UUID(run_id)) == 0
    )
    assert (
        await _items.status_counts(env.session, organization_id=other_org, run_id=UUID(run_id))
        == {}
    )
    assert (
        await _items.pending_targets(env.session, organization_id=other_org, run_id=UUID(run_id))
        == []
    )
    assert await _items.usage_totals(
        env.session, organization_id=other_org, run_id=UUID(run_id)
    ) == (0, 0, Decimal(0))
    assert (
        await _items.list_for_summary(env.session, organization_id=other_org, run_id=UUID(run_id))
        == []
    )
    mine = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=5
    )
    assert len(mine) == 2 and {m.attempt for m in mine} == {1}
    assert (
        await _items.bump_attempt(
            env.session, organization_id=org_id, item_id=mine[0].id, attempt=1
        )
        == 2
    )
    scored = _status("scored")
    other = uuid4()
    # Only the claim that owns the item (organization and attempt) can finish it.
    assert not await _items.finish(
        env.session, organization_id=org_id, item_id=mine[0].id, attempt=1, status=scored
    )
    assert (
        await _items.finish(
            env.session, organization_id=other, item_id=mine[0].id, attempt=2, status=scored
        )
        is False
    )
    assert (
        await _items.bump_attempt(env.session, organization_id=other, item_id=mine[1].id, attempt=1)
        is None
    )
    assert (
        await _items.finish(
            env.session, organization_id=org_id, item_id=mine[0].id, attempt=2, status=scored
        )
        is True
    )
    assert (
        await _items.finish(
            env.session, organization_id=org_id, item_id=mine[0].id, attempt=2, status=scored
        )
        is False
    )
    assert (
        await _items.bump_attempt(
            env.session, organization_id=org_id, item_id=mine[0].id, attempt=2
        )
        is None
    )
    assert await _items.requeue(env.session, organization_id=org_id, claims=[]) == 0
    assert await _items.requeue(env.session, organization_id=other, claims=[(mine[1].id, 1)]) == 0
    # A claim whose token is not the item's attempt (another delivery took it) matches nothing.
    assert await _items.requeue(env.session, organization_id=org_id, claims=[(mine[1].id, 9)]) == 0
    assert (
        await _items.requeue(
            env.session, organization_id=org_id, claims=[(mine[0].id, 2), (mine[1].id, 1)]
        )
        == 1
    )


def _status(name: str) -> Any:
    from app.models.enums import EvaluationRunItemStatus

    return EvaluationRunItemStatus(name)


@pytest.mark.asyncio
async def test_result_upsert_is_keyed_by_the_item(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    question_id = (await env.session.execute(select(EvaluationQuestion.id))).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question_id, "h", 0)],
    )
    (claimed,) = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
    )

    def payload(answer: str, cost: float | None) -> ResultPayload:
        return ResultPayload(answer, 1.0, None, None, None, 5, {"k": answer}, 3, 4, cost)

    for answer in ("first", "second"):
        await _items.upsert_result(
            env.session,
            organization_id=org_id,
            run_id=UUID(run_id),
            item=claimed,
            payload=payload(answer, 0.5),
        )
    await _items.upsert_result(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        item=claimed,
        payload=payload("third", None),
    )
    rows = list((await env.session.execute(select(EvaluationResult))).scalars())
    assert len(rows) == 1
    assert rows[0].generated_answer == "third" and rows[0].cost_usd is None
    assert rows[0].organization_id == org_id and rows[0].run_item_id == claimed.id


@pytest.mark.asyncio
async def test_result_upsert_survives_a_concurrent_insert(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    question_id = (await env.session.execute(select(EvaluationQuestion.id))).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question_id, "h", 0)],
    )
    (claimed,) = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
    )
    payload = ResultPayload("a", None, None, None, None, None, {})
    real_flush = env.session.flush
    state = {"raised": False}

    async def flaky_flush(*args: Any, **kwargs: Any) -> None:
        if not state["raised"] and any(isinstance(o, EvaluationResult) for o in env.session.new):
            state["raised"] = True
            raise IntegrityError("insert", {}, Exception("duplicate"))
        await real_flush(*args, **kwargs)

    monkeypatch.setattr(env.session, "flush", flaky_flush)
    await _items.upsert_result(
        env.session, organization_id=org_id, run_id=UUID(run_id), item=claimed, payload=payload
    )
    assert state["raised"] is True
    assert len(list((await env.session.execute(select(EvaluationResult))).scalars())) == 1


@pytest.mark.asyncio
async def test_result_upsert_gives_up_after_two_conflicts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    item = ClaimedItem(uuid4(), uuid4(), "h", 0, 0, 1)

    async def always(*_: Any, **__: Any) -> None:
        raise IntegrityError("insert", {}, Exception("duplicate"))

    monkeypatch.setattr(env.session, "flush", always)
    with pytest.raises(RuntimeError, match="did not settle"):
        await _items.upsert_result(
            env.session,
            organization_id=org_id,
            run_id=UUID(run_id),
            item=item,
            payload=ResultPayload(None, None, None, None, None, None, {}),
        )


@pytest.mark.asyncio
async def test_cancel_request_states_and_tenant_isolation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    rid = UUID(run_id)
    # Another organization sees nothing and changes nothing.
    assert await _control.request_cancel(env.session, organization_id=uuid4(), run_id=rid) is None
    assert (await _row(env.session, run_id)).status == "queued"
    assert await _control.get(env.session, organization_id=uuid4(), run_id=rid) is None
    # Queued: cancelled at once.
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelled"
    )
    run = await _row(env.session, run_id)
    assert (run.status, run.outcome) == ("cancelled", "cancelled")
    assert run.cancel_requested_at is not None and run.completed_at is not None
    # Finished: unchanged.
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelled"
    )
    # Running: cancelling, and a second request keeps the first timestamp.
    await env.session.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == rid)
        .values(status="running", cancel_requested_at=None)
    )
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelling"
    )
    first = (await _row(env.session, run_id)).cancel_requested_at
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelling"
    )
    assert (await _row(env.session, run_id)).cancel_requested_at == first


@pytest.mark.asyncio
async def test_active_runs_count_only_recent_runs_of_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    now = datetime.now(UTC)
    await env.session.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == UUID(run_id))
        .values(status="running", started_at=now)
    )
    await env.session.commit()

    async def count(org: UUID, exclude: UUID, after: datetime) -> int:
        return await _control.count_active_for_org(
            env.session, organization_id=org, exclude_run_id=exclude, seen_after=after
        )

    old = now - timedelta(hours=1)
    assert await count(org_id, uuid4(), old) == 1
    assert await count(org_id, UUID(run_id), old) == 0
    assert await count(uuid4(), uuid4(), old) == 0
    # A run that died long ago (the single task engine never heartbeats) stops counting.
    assert await count(org_id, uuid4(), now + timedelta(minutes=1)) == 0


@pytest.mark.asyncio
async def test_merge_config_on_a_missing_run_is_a_no_op(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    await _control.merge_config(env.session, organization_id=org_id, run_id=uuid4(), patch={"a": 1})
    await _control.merge_config(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        patch={"a": 1},
        state_patch={"b": 2},
    )
    await _control.merge_config(
        env.session, organization_id=org_id, run_id=UUID(run_id), patch={}, state_patch={"c": 3}
    )
    config = (await _row(env.session, run_id)).config
    assert config["a"] == 1 and config["engine_state"] == {"b": 2, "c": 3}
