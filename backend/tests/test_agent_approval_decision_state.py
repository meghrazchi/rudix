"""What a decision on an approval leaves behind: a run that goes on, and a stored expiry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from agent_worker_support import (
    AgentWorkerEnv,
    add_user,
    agent_env,  # noqa: F401  (fixture)
    api_client,
    build_runtime,
    headers_for,
)
from sqlalchemy import select, update

from app.models.agent import AgentApproval, AgentRun
from app.models.enums import OrganizationRole
from app.workers import async_runtime

RUNS = "/api/v1/agent/runs"
BODY = {
    "agentic_mode": True,
    "request": {"objective": "Answer the policy question", "mode": "answer"},
}


@pytest.fixture
def inline_env(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> AgentWorkerEnv:
    # The eager task runs in a thread; give it its own event loop.
    monkeypatch.setattr(async_runtime, "_worker_loop", None)
    monkeypatch.setattr("app.core.config.settings.agent_run_execution", "inline")
    agent_env.use_runtime(build_runtime(agent_env.tools, side_effect=True, approval=True))
    return agent_env


async def _one(env: AgentWorkerEnv, model: Any, row_id: UUID) -> Any:
    async with env.factory() as session:
        return (await session.execute(select(model).where(model.id == row_id))).scalar_one()


async def _change(env: AgentWorkerEnv, statement: Any) -> None:
    async with env.factory() as session:
        await session.execute(statement)
        await session.commit()


async def _waiting_run(env: AgentWorkerEnv, client: Any) -> tuple[UUID, UUID, dict[str, str]]:
    """A run started inline that waits for an approval, and an admin's headers."""
    seeded = await env.aseed()
    admin_id, _ = await add_user(env, seeded.organization_id, OrganizationRole.admin)
    member = await headers_for(env, seeded.user_id, seeded.organization_id)
    created = await client.post(RUNS, headers=member, json=BODY)
    assert created.status_code == 201
    assert created.json()["run"]["status"] == "waiting_approval"
    run_id = UUID(created.json()["run"]["run_id"])
    async with env.factory() as session:
        approval_id = (
            await session.execute(
                select(AgentApproval.id).where(AgentApproval.agent_run_id == run_id)
            )
        ).scalar_one()
    return run_id, approval_id, await headers_for(env, admin_id, seeded.organization_id)


def _url(run_id: UUID, approval_id: UUID) -> str:
    return f"{RUNS}/{run_id}/approvals/{approval_id}/decision"


@pytest.mark.asyncio
async def test_an_inline_run_continues_after_its_approval(inline_env: AgentWorkerEnv) -> None:
    async with api_client(inline_env) as client:
        run_id, approval_id, admin = await _waiting_run(inline_env, client)
        assert inline_env.tools.calls == {"search": 1, "answer": 0}
        decided = await client.post(
            _url(run_id, approval_id), headers=admin, json={"status": "approved"}
        )
        assert decided.status_code == 200
        again = await client.post(
            _url(run_id, approval_id), headers=admin, json={"status": "approved"}
        )
        assert again.status_code == 409
    run = await _one(inline_env, AgentRun, run_id)
    assert run.status == "completed"
    assert run.lease_owner is None
    # The finished step is not repeated and the approved one runs once.
    assert inline_env.tools.calls == {"search": 1, "answer": 1}


@pytest.mark.asyncio
async def test_a_finished_inline_run_keeps_no_request_copy(
    inline_env: AgentWorkerEnv,
) -> None:
    inline_env.use_runtime(build_runtime(inline_env.tools))
    seeded = await inline_env.aseed()
    async with api_client(inline_env) as client:
        headers = await headers_for(inline_env, seeded.user_id, seeded.organization_id)
        created = await client.post(RUNS, headers=headers, json=BODY)
    assert created.json()["run"]["status"] == "completed"
    run = await _one(inline_env, AgentRun, UUID(created.json()["run"]["run_id"]))
    assert run.request_snapshot is None


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["request", "tool"])
async def test_a_run_that_cannot_continue_ends_with_a_clear_error(
    inline_env: AgentWorkerEnv, missing: str
) -> None:
    async with api_client(inline_env) as client:
        run_id, approval_id, admin = await _waiting_run(inline_env, client)
        if missing == "request":  # paused by an earlier release
            await _change(
                inline_env,
                update(AgentRun).where(AgentRun.id == run_id).values(request_snapshot=None),
            )
        else:  # requested by hand, without a tool
            await _change(
                inline_env,
                update(AgentRun).where(AgentRun.id == run_id).values(observations_json={}),
            )
            await _change(
                inline_env,
                update(AgentApproval)
                .where(AgentApproval.id == approval_id)
                .values(request_payload_json={}),
            )
        decided = await client.post(
            _url(run_id, approval_id), headers=admin, json={"status": "approved"}
        )
        assert decided.status_code == 200
        assert decided.json()["status"] == "approved"
    run = await _one(inline_env, AgentRun, run_id)
    assert run.status == "failed"
    assert run.error_details_json["code"] == "run_not_resumable"
    assert run.completed_at is not None
    assert inline_env.tools.calls["answer"] == 0


@pytest.mark.asyncio
async def test_an_expired_approval_stays_expired(inline_env: AgentWorkerEnv) -> None:
    async with api_client(inline_env) as client:
        run_id, approval_id, admin = await _waiting_run(inline_env, client)
        await _change(
            inline_env,
            update(AgentApproval)
            .where(AgentApproval.id == approval_id)
            .values(expires_at=datetime.now(tz=UTC) - timedelta(minutes=1)),
        )
        first = await client.post(
            _url(run_id, approval_id), headers=admin, json={"status": "approved"}
        )
        assert first.json()["detail"]["code"] == "approval_expired"
        second = await client.post(
            _url(run_id, approval_id), headers=admin, json={"status": "approved"}
        )
    assert (await _one(inline_env, AgentApproval, approval_id)).status == "expired"
    assert second.json()["detail"]["code"] == "approval_not_actionable"
