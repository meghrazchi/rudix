"""Cross-run cache of read-only agent tool results (R13-06)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories import AgentRunRepository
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
from app.domains.agents.services import tool_result_cache as trc
from app.domains.agents.services.tool_registry import build_default_tool_specs
from app.models import Organization, User
from app.models.enums import AgentRunStatus


def _spec(**values: Any) -> ToolSpec:
    fields: dict[str, Any] = {
        "name": "search_documents",
        "description": "List documents for the cache tests.",
        "capability": "documents.read",
        "effect_policy": ToolEffectPolicy.read_only,
        "required_roles": ["viewer", "admin"],
        "surfaces": [ToolSurface.api],
        "budget": ToolBudget(max_calls_per_run=5, timeout_ms=500),
        "redaction": ToolRedactionPolicy(output_keys=["token"]),
        "cacheable_output": True,
    }
    fields.update(values)
    return ToolSpec(**fields)


def _principal(user_id: UUID, organization_id: UUID, role: str = "viewer") -> Any:
    return AuthenticatedPrincipal(
        user_id=str(user_id),
        organization_id=str(organization_id),
        email="cache@example.com",
        roles=[role],
        auth_provider="app",
    )


class _FakeCache:
    """In-memory stand-in for the application cache: org-scoped like ``cache_batch``."""

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], dict[str, Any]] = {}
        self.fingerprint: str | None = "fp-1"
        self.fail_read = False
        self.fail_write = False
        self.reads = 0
        self.ttls: list[int] = []

    async def read_many(self, *, scope: Any, namespace: str, key_ids: Any, adapter: Any) -> Any:
        del adapter
        self.reads += 1
        if self.fail_read:
            raise ConnectionError("redis down")
        assert namespace == "agent_tool"
        hits = {
            key: self.values[(scope.scope_id, key)]
            for key in key_ids
            if (scope.scope_id, key) in self.values
        }
        return 1, hits

    async def write_many(
        self, *, scope: Any, version: Any, namespace: str, values: Any, ttl: int, adapter: Any
    ) -> None:
        del adapter, version
        if self.fail_write:
            raise ConnectionError("redis down")
        assert namespace == "agent_tool"
        self.ttls.append(ttl)
        for key, value in values.items():
            self.values[(scope.scope_id, key)] = value

    async def fingerprint_of(self, *args: Any, **kwargs: Any) -> str | None:
        del args, kwargs
        return self.fingerprint


@pytest.fixture
def fake_cache(monkeypatch: pytest.MonkeyPatch) -> _FakeCache:
    fake = _FakeCache()
    monkeypatch.setattr(trc, "read_many", fake.read_many)
    monkeypatch.setattr(trc, "write_many", fake.write_many)
    monkeypatch.setattr(trc, "cache_available", lambda: True)
    monkeypatch.setattr(
        "app.application.chat.permission_fingerprint.compute_permission_fingerprint",
        fake.fingerprint_of,
    )
    monkeypatch.setattr(settings, "agent_tool_cache_enabled", True)
    return fake


@pytest_asyncio.fixture
async def subjects(db_session: AsyncSession) -> tuple[UUID, UUID, UUID, UUID]:
    org_a = Organization(name="Tool Cache Org A", slug="tool-cache-org-a")
    org_b = Organization(name="Tool Cache Org B", slug="tool-cache-org-b")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    user_a = User(organization_id=org_a.id, external_auth_id="tc-a", email="tc-a@example.com")
    user_b = User(organization_id=org_b.id, external_auth_id="tc-b", email="tc-b@example.com")
    db_session.add_all([user_a, user_b])
    await db_session.flush()
    return org_a.id, user_a.id, org_b.id, user_b.id


class _Tool:
    def __init__(self, output: dict[str, Any] | None = None) -> None:
        self.calls: list[ToolCall] = []
        self.output = output or {"items": [{"document_id": "d1"}], "token": "secret"}

    async def __call__(self, call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del principal
        self.calls.append(call)
        return dict(self.output)


def _executor(tool: _Tool, spec: ToolSpec | None = None) -> AgentToolExecutor:
    registry = ToolRegistry()
    registry.register_tool(spec=spec or _spec(), handler=tool)
    return AgentToolExecutor(registry=registry)


async def _call(
    db_session: AsyncSession,
    executor: AgentToolExecutor,
    org: UUID,
    user: UUID,
    *,
    role: str = "viewer",
    arguments: dict[str, Any] | None = None,
    tool_name: str = "search_documents",
    principal_org: UUID | None = None,
) -> Any:
    run = await AgentRunRepository().create_agent_run(
        db_session, organization_id=org, user_id=user, status=AgentRunStatus.running.value
    )
    call = ToolCall(
        run_id=str(run.id),
        tool_name=tool_name,
        organization_id=str(org),
        user_id=str(user),
        arguments=arguments if arguments is not None else {"query": "policy"},
    )
    return await executor.execute(
        session=db_session, call=call, principal=_principal(user, principal_org or org, role)
    )


@pytest.mark.asyncio
async def test_a_later_run_is_served_from_the_cache_redacted(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool)
    first = await _call(db_session, executor, org, user)
    second = await _call(db_session, executor, org, user)
    assert first.success and second.success
    assert len(tool.calls) == 1
    assert second.output == first.output
    # R13-07: the hit is known to the ledger, never serialized (the MCP result is unchanged).
    assert not first.cache_hit and second.cache_hit
    assert "cache_hit" not in second.model_dump()
    # Redaction ran before the value was stored.
    assert second.output["token"] == "***"
    assert [value["token"] for value in fake_cache.values.values()] == ["***"]
    assert fake_cache.ttls == [settings.agent_tool_cache_ttl_seconds]


@pytest.mark.asyncio
async def test_normalized_arguments_share_an_entry_other_arguments_do_not(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org, user, arguments={"query": "policy", "status": None})
    await _call(db_session, executor, org, user, arguments={"query": "  policy "})
    assert len(tool.calls) == 1
    await _call(db_session, executor, org, user, arguments={"query": "other"})
    assert len(tool.calls) == 2


@pytest.mark.asyncio
async def test_an_access_change_is_a_miss(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org, user)
    # A grant, revoke, or document change gives the principal another fingerprint.
    fake_cache.fingerprint = "fp-2"
    await _call(db_session, executor, org, user)
    assert len(tool.calls) == 2
    # The earlier access (revoke undone) finds its own entry again.
    fake_cache.fingerprint = "fp-1"
    await _call(db_session, executor, org, user)
    assert len(tool.calls) == 2


@pytest.mark.asyncio
async def test_another_user_or_role_never_shares_an_entry(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    other = User(organization_id=org, external_auth_id="tc-c", email="tc-c@example.com")
    db_session.add(other)
    await db_session.flush()
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org, user)
    await _call(db_session, executor, org, other.id)
    await _call(db_session, executor, org, user, role="admin")
    assert len(tool.calls) == 3


@pytest.mark.asyncio
async def test_another_organization_never_sees_an_entry(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org_a, user_a, org_b, user_b = subjects
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org_a, user_a)
    await _call(db_session, executor, org_b, user_b)
    assert len(tool.calls) == 2
    assert {scope for scope, _ in fake_cache.values} == {str(org_a), str(org_b)}


@pytest.mark.asyncio
async def test_a_call_naming_another_organization_is_refused_before_the_cache(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org_a, user_a, org_b, _ = subjects
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org_a, user_a)
    reads = fake_cache.reads
    result = await _call(db_session, executor, org_a, user_a, principal_org=org_b)
    assert not result.success
    assert result.error is not None
    assert result.error.code is ToolErrorCode.authorization_failed
    assert fake_cache.reads == reads
    assert len(tool.calls) == 1


@pytest.mark.asyncio
async def test_a_warm_cache_does_not_bypass_the_role_check(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool, _spec(required_roles=["viewer"]))
    assert (await _call(db_session, executor, org, user)).success
    denied = await _call(db_session, executor, org, user, role="member")
    assert not denied.success
    assert denied.error is not None
    assert denied.error.code is ToolErrorCode.authorization_failed
    assert len(tool.calls) == 1


@pytest.mark.asyncio
async def test_input_validation_still_runs_before_the_cache(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool, _spec(budget=ToolBudget(max_input_bytes=512, timeout_ms=500)))
    result = await _call(db_session, executor, org, user, arguments={"query": "x" * 2000})
    assert not result.success
    assert result.error is not None
    assert result.error.code is ToolErrorCode.budget_exceeded
    assert fake_cache.reads == 0
    assert tool.calls == []


@pytest.mark.asyncio
async def test_the_output_budget_applies_to_a_cache_hit(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool({"items": [{"document_id": "d" * 40}] * 30})
    executor = _executor(tool)
    await _call(db_session, executor, org, user)
    # An organization lowering the budget afterwards still bounds a stored output.
    small = _executor(tool, _spec(budget=ToolBudget(max_output_bytes=512, timeout_ms=500)))
    result = await _call(db_session, small, org, user)
    assert not result.success
    assert result.error is not None
    assert result.error.code is ToolErrorCode.budget_exceeded
    assert len(tool.calls) == 1


@pytest.mark.asyncio
async def test_a_side_effect_tool_is_never_cached(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    with pytest.raises(ValueError, match="cacheable_output requires a read_only tool"):
        _spec(effect_policy=ToolEffectPolicy.side_effect)
    # A specification forced past validation is still refused by the lookup.
    forced = _spec().model_copy(update={"effect_policy": ToolEffectPolicy.side_effect})
    assert trc.cacheable(forced) is False
    tool = _Tool()
    executor = _executor(tool, forced)
    for _ in range(2):
        run = await AgentRunRepository().create_agent_run(
            db_session, organization_id=org, user_id=user, status=AgentRunStatus.running.value
        )
        await executor.execute(
            session=db_session,
            call=ToolCall(
                run_id=str(run.id),
                tool_name="search_documents",
                organization_id=str(org),
                user_id=str(user),
                arguments={"query": "policy"},
                idempotency_key=f"{run.id}:1:search_documents",
            ),
            principal=_principal(user, org),
        )
    assert len(tool.calls) == 2
    assert fake_cache.reads == 0
    assert fake_cache.values == {}


@pytest.mark.asyncio
async def test_a_tool_without_the_flag_is_not_cached(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool, _spec(cacheable_output=False))
    await _call(db_session, executor, org, user)
    await _call(db_session, executor, org, user)
    assert len(tool.calls) == 2
    assert fake_cache.reads == 0


def test_only_the_two_deterministic_tools_are_cacheable() -> None:
    specs = build_default_tool_specs()
    assert {spec.name for spec in specs if spec.cacheable_output} == {
        "search_documents",
        "get_document_outline",
    }
    for spec in specs:
        if spec.cacheable_output:
            assert spec.effect_policy is ToolEffectPolicy.read_only


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", ["switch", "unavailable", "no_fingerprint", "no_session"])
async def test_cases_where_the_cache_does_not_apply(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID, UUID],
    fake_cache: _FakeCache,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
) -> None:
    org, user, _, _ = subjects
    if reason == "switch":
        monkeypatch.setattr(settings, "agent_tool_cache_enabled", False)
    elif reason == "unavailable":
        monkeypatch.setattr(trc, "cache_available", lambda: False)
    elif reason == "no_fingerprint":
        fake_cache.fingerprint = None
    tool = _Tool()
    executor = _executor(tool)
    if reason == "no_session":
        run_call = ToolCall(
            run_id="run-no-session",
            tool_name="search_documents",
            organization_id=str(org),
            user_id=str(user),
            arguments={"query": "policy"},
        )
        for _ in range(2):
            await executor.execute(session=None, call=run_call, principal=_principal(user, org))
    else:
        await _call(db_session, executor, org, user)
        await _call(db_session, executor, org, user)
    assert len(tool.calls) == 2
    assert fake_cache.values == {}


@pytest.mark.asyncio
async def test_a_cache_failure_is_a_miss_and_never_fails_the_call(
    db_session: AsyncSession, subjects: tuple[UUID, UUID, UUID, UUID], fake_cache: _FakeCache
) -> None:
    org, user, _, _ = subjects
    tool = _Tool()
    executor = _executor(tool)
    fake_cache.fail_read = True
    first = await _call(db_session, executor, org, user)
    assert first.success
    fake_cache.fail_read = False
    fake_cache.fail_write = True
    second = await _call(db_session, executor, org, user)
    assert second.success
    assert len(tool.calls) == 2
    assert fake_cache.values == {}


@pytest.mark.asyncio
async def test_a_slot_without_a_key_stores_nothing(fake_cache: _FakeCache) -> None:
    await trc.ToolCacheSlot().store({"a": 1})
    assert fake_cache.values == {}


@pytest.mark.asyncio
async def test_the_cache_off_switch_of_the_application_cache_reads_as_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trc, "cache_available", lambda: False)
    slot = await trc.open_slot(
        session=object(),  # type: ignore[arg-type]
        spec=_spec(),
        call=ToolCall(
            run_id="run-1",
            tool_name="search_documents",
            organization_id=str(uuid4()),
            user_id=str(uuid4()),
            arguments={},
        ),
        principal=_principal(uuid4(), uuid4()),
    )
    assert slot.hit is None and slot.key is None


def test_arguments_are_normalized_and_the_key_has_no_text() -> None:
    assert trc.normalize_arguments(
        {"b": " x ", "a": None, "c": {"d": " y ", "e": None}, "f": [" z ", None, 3]}
    ) == {"b": "x", "c": {"d": "y"}, "f": ["z", 3]}
    assert trc.call_identity("t", {"b": 1, "a": 2}) == trc.call_identity("t", {"a": 2, "b": 1})
    org, user = uuid4(), uuid4()
    call = ToolCall(
        run_id="run-1",
        tool_name="search_documents",
        organization_id=str(org),
        user_id=str(user),
        arguments={"query": "confidential merger"},
    )
    key = trc.cache_key(call=call, principal=_principal(user, org), fingerprint="fp")
    assert "confidential" not in key and len(key) == 64
    permitted = _principal(user, org).model_copy(update={"api_key_permissions": frozenset({"a"})})
    assert trc.cache_key(call=call, principal=permitted, fingerprint="fp") != key


@pytest.mark.asyncio
async def test_a_cache_that_cannot_be_read_gives_no_slot(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID, UUID],
    fake_cache: _FakeCache,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, user, _, _ = subjects

    async def _no_version(**_: Any) -> tuple[None, dict[str, Any]]:
        return None, {}

    monkeypatch.setattr(trc, "read_many", _no_version)
    tool = _Tool()
    executor = _executor(tool)
    await _call(db_session, executor, org, user)
    await _call(db_session, executor, org, user)
    assert len(tool.calls) == 2
    assert fake_cache.values == {}
