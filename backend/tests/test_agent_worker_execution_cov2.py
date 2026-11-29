"""Remaining branches of ``app.application.agents.worker_execution`` (coverage round 2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from agent_worker_support import (
    AgentWorkerEnv,
    _submit,
    agent_env,  # noqa: F401  (fixture)
)
from redis_fakes import FakeRedis
from sqlalchemy import delete

from app.application.agents import worker_execution as we
from app.domains.agents.schemas import AgentRuntimeRequest
from app.models.agent import AgentApproval, AgentRun
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.workers.base_task import TransientTaskError


def test_default_factories_delegate(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.clients import factory
    from app.db import session as db_session

    monkeypatch.setattr(db_session, "SessionLocal", lambda: "session")
    monkeypatch.setattr(db_session, "maintenance_session", lambda: "maintenance")
    assert we._default_session_factory() == "session"
    assert we._default_maintenance_factory() == "maintenance"

    monkeypatch.setattr(factory, "create_redis_client", lambda _settings: "redis")
    assert we._default_redis() == "redis"

    def boom(_settings: Any) -> Any:
        raise RuntimeError("no redis")

    monkeypatch.setattr(factory, "create_redis_client", boom)
    assert we._default_redis() is None


def test_default_runtime_is_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(we, "_runtime", None)
    first = we._default_runtime()
    assert we._default_runtime() is first


@pytest.mark.asyncio
async def test_owner_elsewhere_swallows_lookup_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> Any:
        raise RuntimeError("db down")

    monkeypatch.setattr(we.deps, "maintenance_factory", broken)
    assert await we._owner_elsewhere(uuid4()) is None


@pytest.mark.asyncio
async def test_rebuild_principal_denies_missing_user_and_underprivileged_role(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    runtime = agent_env.runtime
    request = AgentRuntimeRequest(objective="Answer the policy question", mode="answer")
    async with agent_env.factory() as session:
        orphan = SimpleNamespace(user_id=None)
        assert (
            await we.rebuild_principal(
                session,
                run=orphan,
                request=request,
                runtime=runtime,  # type: ignore[arg-type]
            )
            is None
        )

    viewer = await agent_env.aseed(role=OrganizationRole.viewer)
    run_id = await _submit(agent_env.factory, viewer, request)
    async with agent_env.factory() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        # A viewer may start runs, but not use the member-only answer tool.
        assert (
            await we.rebuild_principal(session, run=run, request=request, runtime=runtime) is None
        )

    removed = await agent_env.aseed(role=OrganizationRole.member)
    removed_run = await _submit(agent_env.factory, removed, request)
    async with agent_env.factory() as session:
        await session.execute(
            delete(OrganizationMember).where(OrganizationMember.user_id == removed.user_id)
        )
        await session.commit()
    async with agent_env.factory() as session:
        run = await session.get(AgentRun, removed_run)
        assert run is not None
        # Membership revoked after submission: the run has no valid principal.
        assert (
            await we.rebuild_principal(session, run=run, request=request, runtime=runtime) is None
        )

    member = await agent_env.aseed(role=OrganizationRole.member)
    member_run = await _submit(agent_env.factory, member, request)
    async with agent_env.factory() as session:
        run = await session.get(AgentRun, member_run)
        assert run is not None
        principal = await we.rebuild_principal(session, run=run, request=request, runtime=runtime)
        assert principal is not None
        assert principal.roles == ["member"]
        assert principal.organization_id == str(member.organization_id)


@pytest.mark.asyncio
async def test_apply_approval_requires_a_tool_name(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded = await agent_env.aseed()
    request = AgentRuntimeRequest(objective="Answer the policy question", mode="answer")
    run_id = await _submit(agent_env.factory, seeded, request)
    async with agent_env.factory() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        approval = AgentApproval(
            organization_id=seeded.organization_id,
            agent_run_id=run_id,
            requested_by_user_id=seeded.user_id,
            status="approved",
            request_payload_json={},
        )
        session.add(approval)
        await session.flush()
        run.observations_json = {}
        assert await we._apply_approval(session, run, approval.id) is False
        # Unknown approval ids are refused too.
        assert await we._apply_approval(session, run, uuid4()) is False


@pytest.mark.asyncio
async def test_failure_recording_error_becomes_transient(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await agent_env.aseed()
    request = AgentRuntimeRequest(objective="Answer the policy question", mode="answer")
    run_id = await _submit(agent_env.factory, seeded, request)

    async def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("execution blew up")

    async def cannot_record(**kwargs: Any) -> Any:
        raise RuntimeError("cannot record failure")

    monkeypatch.setattr(we, "_execute", explode)
    runtime = SimpleNamespace(fail_queued=cannot_record)
    async with agent_env.factory() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        with pytest.raises(TransientTaskError, match="could not be recorded"):
            await we._run_locked(
                session,
                runtime,  # type: ignore[arg-type]
                FakeRedis(),
                run=run,
                owner="owner-1",
            )


class _ClosingFailsRedis(FakeRedis):
    closed = False

    async def aclose(self) -> None:
        type(self).closed = True
        raise RuntimeError("close failed")


@pytest.mark.asyncio
async def test_redis_close_errors_do_not_fail_the_run(
    agent_env: AgentWorkerEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seeded = await agent_env.aseed()
    request = AgentRuntimeRequest(objective="Answer the policy question", mode="answer")
    run_id = await _submit(agent_env.factory, seeded, request)
    monkeypatch.setattr(we.deps, "redis_factory", lambda: _ClosingFailsRedis())
    result = await we.run_agent_task(
        task_name="agents.run.execute",
        run_id=run_id,
        organization_id=seeded.organization_id,
        owner="owner-close",
    )
    assert result == {"run_id": str(run_id), "status": "completed"}
    assert _ClosingFailsRedis.closed is True
