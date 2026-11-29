"""Agent run repository: not-found/cross-run branches, optional updates, approvals, leases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.agents.repositories import AgentRunRepository
from app.domains.agents.repositories.agent_run_worker import (
    AgentRunWorkerRepository,
    LeaseLostError,
)
from app.domains.agents.repositories.agent_runs import _hash_idempotency_key
from app.models.enums import AgentApprovalStatus, AgentRunStatus

repo = AgentRunRepository()
worker_repo = AgentRunWorkerRepository()


def test_idempotency_key_hash_ignores_blank_keys() -> None:
    assert _hash_idempotency_key(None) is None
    assert _hash_idempotency_key("   ") is None
    hashed = _hash_idempotency_key("  key-1 ")
    assert hashed == _hash_idempotency_key("key-1") and len(hashed or "") == 64


async def _run(session: AsyncSession, org: object, **kw: object) -> object:
    return await repo.create_agent_run(
        session,
        organization_id=org,
        user_id=uuid4(),
        **kw,  # type: ignore[arg-type]
    )


async def test_update_agent_run_applies_objective_budget_costs_and_scopes_org(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    updated = await repo.update_agent_run(
        db_session,
        agent_run_id=run.id,  # type: ignore[attr-defined]
        organization_id=org,
        objective="Find the policy",
        budget={"max_steps": 3},
        costs={"tokens": 12},
    )
    assert updated is not None
    assert updated.objective == "Find the policy"
    assert updated.budget_json == {"max_steps": 3} and updated.costs_json == {"tokens": 12}

    # Another organisation cannot update the run.
    assert (
        await repo.update_agent_run(
            db_session,
            agent_run_id=run.id,  # type: ignore[attr-defined]
            organization_id=uuid4(),
            objective="hijack",
        )
        is None
    )
    assert (
        await repo.update_agent_run(
            db_session, agent_run_id=uuid4(), organization_id=org, status="completed"
        )
        is None
    )


async def test_update_agent_step_not_found_wrong_run_and_observation(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    step = await repo.create_agent_step(
        db_session,
        agent_run_id=run.id,  # type: ignore[attr-defined]
        organization_id=org,
        user_id=uuid4(),
        sequence=1,
        step_name="plan",
    )
    assert (
        await repo.update_agent_step(db_session, agent_step_id=uuid4(), organization_id=org) is None
    )
    # A step is only updatable through the run that owns it.
    assert (
        await repo.update_agent_step(
            db_session, agent_step_id=step.id, organization_id=org, agent_run_id=uuid4()
        )
        is None
    )
    updated = await repo.update_agent_step(
        db_session,
        agent_step_id=step.id,
        organization_id=org,
        agent_run_id=run.id,  # type: ignore[attr-defined]
        observation={"note": "ok"},
        error_message="soft failure",
    )
    assert updated is not None
    assert updated.observation_json == {"note": "ok"}
    assert updated.error_message == "soft failure"


async def test_tool_call_lookup_and_update_scoping(db_session: AsyncSession) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    call = await repo.create_agent_tool_call(
        db_session,
        agent_run_id=run.id,  # type: ignore[attr-defined]
        organization_id=org,
        user_id=uuid4(),
        tool_name="search",
        surface="api",
        effect_policy="read_only",
        call_id="call-1",
    )
    found = await repo.get_agent_tool_call_by_call_id(
        db_session, call_id="call-1", organization_id=org
    )
    assert found is not None and found.id == call.id
    assert (
        await repo.get_agent_tool_call_by_call_id(
            db_session, call_id="call-1", organization_id=uuid4()
        )
        is None
    )
    assert (
        await repo.get_agent_tool_call_by_call_id(
            db_session, call_id="missing", organization_id=org
        )
        is None
    )

    assert (
        await repo.update_agent_tool_call(db_session, tool_call_id=uuid4(), organization_id=org)
        is None
    )
    assert (
        await repo.update_agent_tool_call(
            db_session, tool_call_id=call.id, organization_id=org, agent_run_id=uuid4()
        )
        is None
    )


async def test_approval_expiry_and_run_failure_can_be_org_scoped(
    db_session: AsyncSession,
) -> None:
    org, other = uuid4(), uuid4()
    now = datetime.now(UTC)
    waiting = await _run(db_session, org, status=AgentRunStatus.waiting_approval.value)
    other_waiting = await _run(db_session, other, status=AgentRunStatus.waiting_approval.value)
    for run, organization in ((waiting, org), (other_waiting, other)):
        await repo.create_agent_approval(
            db_session,
            organization_id=organization,
            agent_run_id=run.id,  # type: ignore[attr-defined]
            expires_at=now - timedelta(minutes=1),
        )

    expired = await repo.expire_pending_approvals(db_session, organization_id=org, now=now)
    assert expired == 1
    failed = await repo.fail_runs_for_expired_approvals(db_session, organization_id=org)
    assert failed == 1
    await db_session.refresh(waiting)
    await db_session.refresh(other_waiting)
    assert waiting.status == AgentRunStatus.failed.value  # type: ignore[attr-defined]
    assert other_waiting.status == AgentRunStatus.waiting_approval.value  # type: ignore[attr-defined]


async def test_approval_comment_and_update_require_matching_run(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    approval = await repo.create_agent_approval(
        db_session,
        organization_id=org,
        agent_run_id=run.id,  # type: ignore[attr-defined]
    )
    common = {"approval_id": approval.id, "organization_id": org}
    assert (
        await repo.append_approval_comment(
            db_session,
            agent_run_id=uuid4(),
            commenter_user_id=uuid4(),
            comment="hello",
            **common,  # type: ignore[arg-type]
        )
        is None
    )
    assert (
        await repo.update_agent_approval(
            db_session,
            agent_run_id=uuid4(),
            status=AgentApprovalStatus.approved.value,
            **common,  # type: ignore[arg-type]
        )
        is None
    )
    commented = await repo.append_approval_comment(
        db_session,
        agent_run_id=run.id,  # type: ignore[attr-defined]
        commenter_user_id=uuid4(),
        comment="  looks fine ",
        **common,  # type: ignore[arg-type]
    )
    assert commented is not None
    assert commented.decision_payload_json["comments"][0]["text"] == "looks fine"
    assert commented.status == AgentApprovalStatus.pending.value


# ── worker repository ─────────────────────────────────────────────────────────


async def test_renew_raises_when_lease_is_not_held(db_session: AsyncSession) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    now = datetime.now(UTC)
    with pytest.raises(LeaseLostError):
        await worker_repo.renew(
            db_session,
            run_id=run.id,  # type: ignore[attr-defined]
            organization_id=org,
            owner="task-1",
            lease_seconds=30,
            now=now,
        )
    assert await worker_repo.acquire(
        db_session,
        run_id=run.id,  # type: ignore[attr-defined]
        organization_id=org,
        owner="task-1",
        lease_seconds=30,
        now=now,
    )
    await worker_repo.renew(
        db_session,
        run_id=run.id,  # type: ignore[attr-defined]
        organization_id=org,
        owner="task-1",
        lease_seconds=60,
        now=now,
    )
    with pytest.raises(LeaseLostError):
        await worker_repo.renew(
            db_session,
            run_id=run.id,  # type: ignore[attr-defined]
            organization_id=org,
            owner="someone-else",
            lease_seconds=60,
            now=now,
        )


async def test_read_status_missing_run_returns_none(db_session: AsyncSession) -> None:
    org = uuid4()
    run = await _run(db_session, org)
    assert await worker_repo.read_status(db_session, run_id=uuid4(), organization_id=org) is None
    assert (
        await worker_repo.read_status(
            db_session,
            run_id=run.id,
            organization_id=uuid4(),  # type: ignore[attr-defined]
        )
        is None
    )
    status = await worker_repo.read_status(
        db_session,
        run_id=run.id,
        organization_id=org,  # type: ignore[attr-defined]
    )
    assert status == (AgentRunStatus.queued.value, None)
