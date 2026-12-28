"""Coverage round 2 for AgentToolExecutor and tool_call_reuse using in-memory fakes."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import (
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolErrorCode,
    ToolRedactionPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import AgentToolExecutor, ToolRegistry
from app.domains.agents.services import tool_executor as te
from app.domains.agents.services.tool_call_reuse import reusable_result
from app.domains.agents.services.tool_policy_overrides import ToolPolicyResolver
from app.models.enums import AgentApprovalStatus

RUN = str(uuid4())
ORG = str(uuid4())
USER = str(uuid4())


@pytest.fixture(autouse=True)
def _monitoring_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """These sessions are bare fakes; activity events have their own tests (R19-02)."""
    monkeypatch.setattr("app.application.ai_security.gate.remembered", lambda _org: False)


def _spec(
    *,
    name: str = "documents.get",
    effect: ToolEffectPolicy = ToolEffectPolicy.read_only,
    approval: bool = False,
    max_calls: int = 2,
    timeout_ms: int = 500,
) -> ToolSpec:
    return ToolSpec(
        name=name,
        description="Test tool used by coverage tests.",
        capability="documents.read",
        effect_policy=effect,
        required_roles=["viewer", "admin"],
        approval_required=approval,
        surfaces=[ToolSurface.api],
        budget=ToolBudget(max_calls_per_run=max_calls, timeout_ms=timeout_ms),
        redaction=ToolRedactionPolicy(output_keys=["answer"]),
    )


def _call(spec: ToolSpec, **overrides: Any) -> ToolCall:
    fields: dict[str, Any] = {
        "run_id": RUN,
        "tool_name": spec.name,
        "organization_id": ORG,
        "user_id": USER,
        "arguments": {"document_id": "d"},
    }
    if spec.effect_policy is ToolEffectPolicy.side_effect:
        fields["idempotency_key"] = "idem-12345"
    fields.update(overrides)
    return ToolCall(**fields)


def _principal() -> Any:
    return AuthenticatedPrincipal(
        user_id=USER, organization_id=ORG, email=None, roles=["viewer"], auth_provider="app"
    )


class _FakeRepo:
    def __init__(self) -> None:
        self.count = 0
        self.approval: Any = None
        self.created: list[dict[str, Any]] = []
        self.updated: list[dict[str, Any]] = []
        self.approvals: list[dict[str, Any]] = []

    async def count_agent_tool_calls(self, session: Any, **_: Any) -> int:
        return self.count

    async def create_agent_approval(self, session: Any, **kwargs: Any) -> Any:
        self.approvals.append(kwargs)
        return SimpleNamespace(id=uuid4())

    async def get_agent_approval(self, session: Any, **_: Any) -> Any:
        return self.approval

    async def create_agent_tool_call(self, session: Any, **kwargs: Any) -> Any:
        self.created.append(kwargs)
        return SimpleNamespace(id=uuid4())

    async def update_agent_tool_call(self, session: Any, **kwargs: Any) -> None:
        self.updated.append(kwargs)


class _FakeAudit:
    def __init__(self) -> None:
        self.actions: list[str] = []

    async def record(self, session: Any, **kwargs: Any) -> None:
        self.actions.append(kwargs["action"])


class _FakeUsage:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.events: list[dict[str, Any]] = []

    async def create_usage_event(self, session: Any, **kwargs: Any) -> None:
        if self.fail:
            raise RuntimeError("db down")
        self.events.append(kwargs)


class _NoOverrides:
    async def overrides_cached(self, session: Any, **_: Any) -> dict[str, Any]:
        return {}


def _executor(
    spec: ToolSpec, handler: Any, *, usage: _FakeUsage | None = None
) -> tuple[AgentToolExecutor, _FakeRepo, _FakeAudit, _FakeUsage]:
    registry = ToolRegistry()
    registry.register_tool(spec=spec, handler=handler)
    repo, audit, usage_repo = _FakeRepo(), _FakeAudit(), usage or _FakeUsage()
    executor = AgentToolExecutor(
        registry=registry,
        repository=repo,  # type: ignore[arg-type]
        audit_service=audit,  # type: ignore[arg-type]
        usage_repository=usage_repo,  # type: ignore[arg-type]
        policy_resolver=ToolPolicyResolver(repository=_NoOverrides()),  # type: ignore[arg-type]
    )
    return executor, repo, audit, usage_repo


def test_parse_uuid_rejects_garbage() -> None:
    assert te._parse_uuid("nope") is None
    assert te._parse_uuid(None) is None  # type: ignore[arg-type]
    assert te._parse_uuid(RUN) is not None


# ---- execute --------------------------------------------------------------------------------


async def test_execute_returns_reused_result_for_idempotent_side_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spec = _spec(name="documents.reindex", effect=ToolEffectPolicy.side_effect)
    executed: list[bool] = []

    async def handler(call: Any, principal: Any) -> dict[str, Any]:
        executed.append(True)
        return {}

    executor, _, _, _ = _executor(spec, handler)

    class _Worker:
        async def find_succeeded_tool_call(self, session: Any, **_: Any) -> Any:
            return SimpleNamespace(output_json={"queued": True}, call_id="prev-1")

    executor._worker_repository = _Worker()  # type: ignore[assignment]
    result = await executor.execute(session=object(), call=_call(spec), principal=_principal())  # type: ignore[arg-type]
    assert result.success is True
    assert result.output == {"queued": True}
    assert result.latency_ms == 0
    assert executed == []


async def test_reusable_result_guards() -> None:
    spec = _spec(name="documents.reindex", effect=ToolEffectPolicy.side_effect)
    read_only = _spec()

    class _Worker:
        calls = 0

        async def find_succeeded_tool_call(self, session: Any, **_: Any) -> Any:
            self.calls += 1
            return None

    worker = _Worker()
    call = _call(spec)
    assert await reusable_result(worker, session=None, spec=spec, call=call) is None  # type: ignore[arg-type]
    assert (
        await reusable_result(worker, session=object(), spec=read_only, call=_call(read_only))
        is None
    )  # type: ignore[arg-type]
    no_key = call.model_copy(update={"idempotency_key": None})
    assert await reusable_result(worker, session=object(), spec=spec, call=no_key) is None  # type: ignore[arg-type]
    bad_run = call.model_copy(update={"run_id": "not-a-uuid"})
    assert await reusable_result(worker, session=object(), spec=spec, call=bad_run) is None  # type: ignore[arg-type]
    bad_org = call.model_copy(update={"organization_id": "not-a-uuid"})
    assert await reusable_result(worker, session=object(), spec=spec, call=bad_org) is None  # type: ignore[arg-type]
    assert worker.calls == 0
    assert await reusable_result(worker, session=object(), spec=spec, call=call) is None  # type: ignore[arg-type]
    assert worker.calls == 1


async def test_execute_handles_sync_handlers_and_bad_return_types() -> None:
    spec = _spec()

    def sync_handler(call: Any, principal: Any) -> dict[str, Any]:
        return {"answer": "secret", "ok": True}

    executor, _, _, _ = _executor(spec, sync_handler)
    result = await executor.execute(session=None, call=_call(spec), principal=_principal())
    assert result.success is True
    assert result.output == {"answer": "***", "ok": True}

    for bad in (["list"], "text"):

        def bad_handler(call: Any, principal: Any, _bad: Any = bad) -> Any:
            return _bad

        executor, _, _, _ = _executor(spec, bad_handler)
        failed = await executor.execute(session=None, call=_call(spec), principal=_principal())
        assert failed.success is False
        assert failed.error is not None
        assert failed.error.code is ToolErrorCode.validation_failed
        assert "dictionary" in str(failed.error.details)

    async def bad_async(call: Any, principal: Any) -> Any:
        return "text"

    executor, _, _, _ = _executor(spec, bad_async)
    failed = await executor.execute(session=None, call=_call(spec), principal=_principal())
    assert failed.error is not None
    assert failed.error.code is ToolErrorCode.validation_failed


async def test_run_with_timeout_none_results_and_timeout() -> None:
    spec = _spec(timeout_ms=100)

    async def none_async(call: Any, principal: Any) -> None:
        return None

    def none_sync(call: Any, principal: Any) -> None:
        return None

    executor, _, _, _ = _executor(spec, none_sync)
    call = _call(spec)
    assert (
        await executor._run_with_timeout(
            handler=none_async, call=call, principal=_principal(), timeout_ms=100
        )
        is None
    )
    assert (
        await executor._run_with_timeout(
            handler=none_sync, call=call, principal=_principal(), timeout_ms=100
        )
        is None
    )

    import asyncio

    async def slow(call: Any, principal: Any) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    with pytest.raises(TimeoutError, match="timed out"):
        await executor._run_with_timeout(
            handler=slow, call=call, principal=_principal(), timeout_ms=5
        )
    result = await _executor(spec, slow)[0].execute(session=None, call=call, principal=_principal())
    assert result.error is not None
    assert result.error.code is ToolErrorCode.tool_unavailable
    assert result.error.retryable is True


async def test_execute_unexpected_exception_persists_failure_and_usage() -> None:
    spec = _spec()

    async def handler(call: Any, principal: Any) -> dict[str, Any]:
        raise RuntimeError("provider blew up with sk-secret")

    executor, repo, audit, usage = _executor(spec, handler)
    result = await executor.execute(
        session=object(),  # type: ignore[arg-type]
        call=_call(spec),
        principal=_principal(),
        request_id="req-1",
    )
    assert result.error is not None
    assert result.error.code is ToolErrorCode.internal_error
    assert "sk-secret" not in result.model_dump_json()
    assert repo.updated[0]["status"] == "failed"
    assert audit.actions == ["agent.tool_call.started", "agent.tool_call.failed"]
    assert usage.events[0]["metadata"]["success"] is False


# ---- call budget ----------------------------------------------------------------------------


async def test_enforce_call_budget_paths() -> None:
    spec = _spec(max_calls=1)
    executor, repo, _, _ = _executor(spec, lambda c, p: {})

    # a session with unparsable ids falls back to the transient counter
    odd = _call(spec).model_copy(update={"run_id": "run-not-uuid"})
    await executor._enforce_call_budget(session=object(), call=odd, spec=spec)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="budget exceeded"):
        await executor._enforce_call_budget(session=object(), call=odd, spec=spec)  # type: ignore[arg-type]

    # a session with valid ids uses the persisted count
    repo.count = 1
    with pytest.raises(ValueError, match="budget exceeded"):
        await executor._enforce_call_budget(session=object(), call=_call(spec), spec=spec)  # type: ignore[arg-type]
    repo.count = 0
    await executor._enforce_call_budget(session=object(), call=_call(spec), spec=spec)  # type: ignore[arg-type]


# ---- approvals ------------------------------------------------------------------------------


async def test_enforce_approval_requirement_guards() -> None:
    spec = _spec(name="documents.delete", effect=ToolEffectPolicy.side_effect, approval=True)
    plain = _spec()
    executor, repo, audit, usage = _executor(spec, lambda c, p: {})
    principal = _principal()
    plain_exec, _, _, _ = _executor(plain, lambda c, p: {})
    await plain_exec._enforce_approval_requirement(
        session=None, call=_call(plain), spec=plain, principal=principal, request_id=None
    )

    with pytest.raises(AuthorizationError, match="active database session"):
        await executor._enforce_approval_requirement(
            session=None, call=_call(spec), spec=spec, principal=principal, request_id=None
        )
    bad_ids = _call(spec).model_copy(update={"run_id": "nope"})
    with pytest.raises(AuthorizationError, match="valid UUID"):
        await executor._enforce_approval_requirement(
            session=object(),  # type: ignore[arg-type]
            call=bad_ids,
            spec=spec,
            principal=principal,
            request_id=None,
        )

    with pytest.raises(te.ApprovalRequiredError) as exc:
        await executor._enforce_approval_requirement(
            session=object(),  # type: ignore[arg-type]
            call=_call(spec),
            spec=spec,
            principal=principal,
            request_id="req",
        )
    assert exc.value.approval_id
    assert repo.approvals[0]["status"] == AgentApprovalStatus.pending.value
    assert audit.actions == ["agent.approval.requested"]
    assert usage.events[0]["event_type"] == "agent.approval"


async def test_enforce_approval_requirement_existing_approval_states() -> None:
    spec = _spec(name="documents.delete", effect=ToolEffectPolicy.side_effect, approval=True)
    executor, repo, _, _ = _executor(spec, lambda c, p: {})
    principal = _principal()
    approval_id = str(uuid4())

    async def check(call: ToolCall) -> None:
        await executor._enforce_approval_requirement(
            session=object(),  # type: ignore[arg-type]
            call=call,
            spec=spec,
            principal=principal,
            request_id=None,
        )

    with pytest.raises(AuthorizationError, match="valid UUID"):
        await check(_call(spec, approval_id="nope"))
    with pytest.raises(AuthorizationError, match="not found"):
        await check(_call(spec, approval_id=approval_id))

    repo.approval = SimpleNamespace(id=uuid4(), status=AgentApprovalStatus.pending.value)
    with pytest.raises(te.ApprovalRequiredError):
        await check(_call(spec, approval_id=approval_id))
    for status in (
        AgentApprovalStatus.rejected,
        AgentApprovalStatus.expired,
        AgentApprovalStatus.cancelled,
    ):
        repo.approval = SimpleNamespace(id=uuid4(), status=status.value)
        with pytest.raises(AuthorizationError, match="not active"):
            await check(_call(spec, approval_id=approval_id))
    repo.approval = SimpleNamespace(id=uuid4(), status="mystery")
    with pytest.raises(AuthorizationError, match="not in approved state"):
        await check(_call(spec, approval_id=approval_id))
    # R13-05: an approval that names no tool (made by hand) covers no tool call.
    unnamed: tuple[dict[str, Any] | None, ...] = ({}, None)
    for payload in unnamed:
        repo.approval = SimpleNamespace(
            id=uuid4(), status=AgentApprovalStatus.approved.value, request_payload_json=payload
        )
        with pytest.raises(AuthorizationError, match="does not cover"):
            await check(_call(spec, approval_id=approval_id))
    repo.approval = SimpleNamespace(
        id=uuid4(),
        status=AgentApprovalStatus.approved.value,
        request_payload_json={"tool_name": "documents.delete"},
    )
    await check(_call(spec, approval_id=approval_id))


# ---- persistence helpers --------------------------------------------------------------------


async def test_persist_started_tool_call_guards() -> None:
    spec = _spec()
    executor, repo, audit, _ = _executor(spec, lambda c, p: {})
    kwargs: dict[str, Any] = {
        "principal": _principal(),
        "spec": spec,
        "request_id": None,
        "started_at": datetime.now(tz=UTC),
    }
    call = _call(spec)
    assert await executor._persist_started_tool_call(session=None, call=call, **kwargs) is None
    bad = call.model_copy(update={"run_id": "nope"})
    assert (
        await executor._persist_started_tool_call(session=object(), call=bad, **kwargs)  # type: ignore[arg-type]
        is None
    )
    assert repo.created == []
    persisted = await executor._persist_started_tool_call(session=object(), call=call, **kwargs)  # type: ignore[arg-type]
    assert persisted is not None
    assert audit.actions == ["agent.tool_call.started"]


async def test_persist_finished_tool_call_guards() -> None:
    spec = _spec()
    executor, repo, _, _ = _executor(spec, lambda c, p: {})
    result = SimpleNamespace(output={"a": 1}, error=None, latency_ms=3)
    kwargs: dict[str, Any] = {
        "status": "succeeded",
        "result": result,
        "completed_at": datetime.now(tz=UTC),
    }
    call = _call(spec)
    await executor._persist_finished_tool_call(
        session=None, call=call, persisted_call_id=uuid4(), **kwargs
    )
    await executor._persist_finished_tool_call(
        session=object(),  # type: ignore[arg-type]
        call=call,
        persisted_call_id=None,
        **kwargs,
    )
    bad_org = call.model_copy(update={"organization_id": "nope"})
    await executor._persist_finished_tool_call(
        session=object(),  # type: ignore[arg-type]
        call=bad_org,
        persisted_call_id=uuid4(),
        **kwargs,
    )
    assert repo.updated == []
    await executor._persist_finished_tool_call(
        session=object(),  # type: ignore[arg-type]
        call=call,
        persisted_call_id=uuid4(),
        **kwargs,
    )
    assert repo.updated[0]["output_size_bytes"] == len('{"a": 1}')


async def test_audit_and_usage_helpers_skip_without_session_or_org() -> None:
    spec = _spec()
    executor, _, audit, usage = _executor(spec, lambda c, p: {})
    call = _call(spec)
    bad_org = call.model_copy(update={"organization_id": "nope"})
    await executor._audit_tool_event(
        session=None, call=call, principal=_principal(), request_id=None, action="a", metadata={}
    )
    await executor._audit_tool_event(
        session=object(),  # type: ignore[arg-type]
        call=bad_org,
        principal=_principal(),
        request_id=None,
        action="a",
        metadata={},
    )
    await executor._record_tool_usage_event(
        session=None, call=call, request_id=None, success=True, error_code=None, latency_ms=1
    )
    await executor._record_tool_usage_event(
        session=object(),  # type: ignore[arg-type]
        call=bad_org,
        request_id=None,
        success=True,
        error_code=None,
        latency_ms=1,
    )
    await executor._record_approval_usage_event(
        session=None,
        organization_id=uuid4(),
        user_id=None,
        run_id=uuid4(),
        approval_id=uuid4(),
        status="pending",
        request_id=None,
        tool_name="t",
    )
    assert audit.actions == []
    assert usage.events == []


async def test_usage_event_write_failures_are_swallowed() -> None:
    spec = _spec()
    executor, _, _, usage = _executor(spec, lambda c, p: {}, usage=_FakeUsage(fail=True))
    await executor._record_tool_usage_event(
        session=object(),  # type: ignore[arg-type]
        call=_call(spec),
        request_id="r",
        success=True,
        error_code=None,
        latency_ms=1,
    )
    await executor._record_approval_usage_event(
        session=object(),  # type: ignore[arg-type]
        organization_id=uuid4(),
        user_id=None,
        run_id=uuid4(),
        approval_id=uuid4(),
        status="pending",
        request_id=None,
        tool_name="t",
    )
    assert usage.events == []


def test_safe_failure_result_classifies_budget_and_validation_errors() -> None:
    spec = _spec()
    executor, _, _, _ = _executor(spec, lambda c, p: {})
    call = _call(spec)

    def classify(exc: Exception) -> ToolErrorCode:
        result = executor._safe_failure_result(call=call, exc=exc, request_id=None, latency_ms=1)
        assert result.error is not None
        return result.error.code

    assert classify(ValueError("exceeds max_input_bytes")) is ToolErrorCode.budget_exceeded
    assert classify(ValueError("output max_output_bytes")) is ToolErrorCode.budget_exceeded
    assert classify(ValueError("Tool call budget exceeded")) is ToolErrorCode.budget_exceeded
    assert classify(ValueError("bad shape")) is ToolErrorCode.validation_failed
    assert classify(te.ApprovalRequiredError(approval_id="a")) is ToolErrorCode.approval_required
    assert classify(AuthorizationError("nope")) is ToolErrorCode.authorization_failed


async def test_execute_unregistered_tool_returns_safe_error() -> None:
    spec = _spec()
    executor, _, _, _ = _executor(spec, lambda c, p: {})
    ghost = _call(spec).model_copy(update={"tool_name": "ghost.tool"})
    result = await executor.execute(session=None, call=ghost, principal=_principal())
    assert result.success is False
    assert result.error is not None
    assert result.error.code is ToolErrorCode.tool_unavailable
    assert result.error.details == {"tool_name": "ghost.tool"}


def test_registry_rejects_duplicates_and_resolves_only_complete_tools() -> None:
    spec = _spec()
    registry = ToolRegistry(specs=(spec,))
    with pytest.raises(ValueError, match="Duplicate tool spec"):
        registry.register_spec(spec)
    with pytest.raises(ValueError, match="unknown spec"):
        registry.register_handler(tool_name="ghost", handler=lambda c, p: {})
    assert registry.resolve(spec.name) is None
    assert registry.get_handler(spec.name) is None
    assert registry.is_allowed(spec.name) is True
    assert registry.is_allowed("ghost") is False

    def handler(call: Any, principal: Any) -> dict[str, Any]:
        return {}

    registry.register_handler(tool_name=spec.name, handler=handler)
    with pytest.raises(ValueError, match="Duplicate tool handler"):
        registry.register_handler(tool_name=spec.name, handler=handler)
    assert registry.get_handler(spec.name) is handler
    assert registry.resolve(spec.name) is not None
    assert registry.list_tool_names() == (spec.name,)
    assert registry.list_specs() == (spec,)
