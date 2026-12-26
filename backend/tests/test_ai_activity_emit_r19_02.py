"""Recording activity (1.9.0, R19-02): never fails, never blocks, never carries content."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.ai_security import activity_sources as sources
from app.application.ai_security import detached, emit, gate
from app.auth.models import AuthenticatedPrincipal
from app.core import lifespan
from app.core.config import settings
from app.core.metrics import registry
from app.domains.agents.schemas import (
    ToolCall,
    ToolEffectPolicy,
    ToolError,
    ToolErrorCode,
    ToolResult,
    ToolSpec,
    ToolSurface,
)
from app.domains.ai_security.schemas.activity import (
    MAX_EVENTS_PER_BATCH,
    ActivityEventPayload,
    as_uuid,
    bounded_documents,
    safe_identifier,
)
from app.models.ai_activity import AiActivityEvent
from app.models.feature_flags import OrgFeatureFlagOverride
from app.models.outbox import OutboxMessage
from tests.ai_security_support import activity, factory_of, make_org, queued_events

SECRET = "The merger with Contoso closes on Friday"


@pytest.fixture(autouse=True)
def _fresh_gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    gate.forget_all()
    yield
    gate.forget_all()


@pytest.fixture
def monitoring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)


def _failures(source: str) -> float:
    name = "rudix_ai_activity_emit_failures_total"
    return registry.get_sample_value(name, {"source": source}) or 0.0


def _principal(org: UUID | str, provider: str = "app") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()),
        organization_id=str(org),
        email=None,
        roles=["member"],
        auth_provider=provider,
    )


# --- no content, by structure -----------------------------------------------------------


def test_the_table_has_no_column_that_could_hold_text() -> None:
    columns = AiActivityEvent.__table__.columns
    assert not [c.name for c in columns if isinstance(c.type, sa.Text)]
    words = {"surface", "kind", "outcome", "destination_type", "audience_kind"}
    free = {c.name for c in columns if isinstance(c.type, sa.String)} - words
    assert free == {"idempotency_key", "tool_name", "destination_id"}
    lists = {c.name for c in columns if isinstance(c.type, sa.JSON)}
    assert lists == {
        "document_ids",
        "collection_ids",
        "scope_label_ids",
        "restricted_topic_ids",
        "high_confidence_topic_ids",
    }
    checks = " ".join(
        str(c.sqltext)
        for c in AiActivityEvent.__table__.constraints
        if isinstance(c, sa.CheckConstraint)
    )
    assert all(word in checks for word in words)


@pytest.mark.parametrize("field", ["idempotency_key", "tool_name", "destination_id"])
def test_the_free_strings_refuse_sentences(field: str) -> None:
    with pytest.raises(ValidationError):
        activity(**{field: SECRET})


def test_unknown_fields_are_refused() -> None:
    with pytest.raises(ValidationError):
        activity(prompt=SECRET)
    assert set(ActivityEventPayload.model_fields) <= set(AiActivityEvent.__table__.columns.keys())


def test_identifier_helpers() -> None:
    assert safe_identifier("a.b:c", max_length=10) == "a.b:c"
    assert safe_identifier("x" * 11, max_length=10).startswith("sha256:")
    assert SECRET not in safe_identifier(SECRET, max_length=128)
    one = uuid4()
    assert as_uuid(one) is one and as_uuid(str(one)) == one and as_uuid("no") is None
    assert bounded_documents([one, str(one), "no", uuid4(), uuid4()], limit=2)[1] == 3
    assert bounded_documents("text", limit=2) == ([], 0)


# --- gate -------------------------------------------------------------------------------


async def test_the_flag_is_read_once_and_remembered(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    assert gate.remembered(org.id) is None and not gate.any_enabled()
    assert await gate.monitoring_enabled(db_session, org.id) is False
    db_session.add(
        OrgFeatureFlagOverride(organization_id=org.id, flag_name=gate.FLAG_NAME, enabled=True)
    )
    await db_session.commit()
    assert await gate.monitoring_enabled(db_session, org.id) is False  # remembered
    monkeypatch.setattr(gate, "monotonic", lambda: 10**12)
    assert gate.remembered(org.id) is None
    assert await gate.monitoring_enabled(db_session, org.id) is True
    assert gate.any_enabled()


def test_parked_times_keep_order_and_come_back() -> None:
    leap = datetime(2028, 2, 29, 23, 59, 59, 7, tzinfo=UTC)
    assert emit.parked(leap) > emit.PARKED_FROM and emit.unparked(emit.parked(leap)) == leap
    assert emit.unparked(emit.parked(leap).replace(tzinfo=None)) == leap


def test_the_memo_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate, "_MAX_ORGANIZATIONS", 2)
    first, *rest = [uuid4() for _ in range(3)]
    for item in (first, *rest):
        gate.remember(item, True)
    assert gate.remembered(first) is None and all(gate.remembered(item) for item in rest)


# --- emit -------------------------------------------------------------------------------


async def test_with_the_flag_off_nothing_is_built_or_queried(db_session: AsyncSession) -> None:
    org, _ = await make_org(db_session)
    gate.remember(org.id, False)

    def build() -> list[ActivityEventPayload]:
        raise AssertionError("built although monitoring is off")

    class _NoSession:
        def __getattr__(self, name: str) -> Any:
            raise AssertionError(f"session.{name} used although monitoring is off")

    for enabled in (None, False):
        assert not await emit.emit(
            _NoSession(),  # type: ignore[arg-type]
            organization_id=org.id,
            source="chat",
            build=build,
            enabled=enabled,
        )
    gate.forget_all()
    assert not await emit.emit(db_session, organization_id=org.id, source="chat", build=build)


async def test_the_event_shares_the_fate_of_the_action(
    db_session: AsyncSession, monitoring: None
) -> None:
    org, user = await make_org(db_session)
    org_id = org.id
    await db_session.commit()
    event = activity("a:1")

    async def once() -> bool:
        return await emit.emit(
            db_session, organization_id=org_id, source="chat", build=lambda: [event]
        )

    user.display_name = "The action"
    assert await once()
    await db_session.rollback()
    assert await queued_events(db_session, org_id) == []
    assert await once() and await once()  # a retry adds nothing
    await db_session.commit()
    assert await queued_events(db_session, org_id) == [event]
    assert not await emit.emit(db_session, organization_id=org_id, source="chat", build=list)


async def test_recording_adds_one_insert_to_the_action(
    db_session: AsyncSession, monitoring: None
) -> None:
    """R19-11: whatever an action did, the request writes one outbox row for it."""
    org, _ = await make_org(db_session)
    await db_session.commit()
    writes: list[str] = []

    def note(_: Any, __: Any, statement: str, *___: Any) -> None:
        if not statement.lstrip().upper().startswith(("SELECT", "SAVEPOINT", "RELEASE")):
            writes.append(statement)

    engine = (await db_session.connection()).sync_connection.engine
    sa.event.listen(engine, "before_cursor_execute", note)
    events = [activity(f"a:{number}") for number in range(MAX_EVENTS_PER_BATCH)]
    assert await emit.emit(db_session, organization_id=org.id, source="chat", build=lambda: events)
    await db_session.commit()
    sa.event.remove(engine, "before_cursor_execute", note)
    [statement] = writes
    assert statement.startswith("INSERT INTO outbox_messages")
    assert await db_session.scalar(select(func.count()).select_from(AiActivityEvent)) == 0


async def test_the_relay_never_publishes_activity_rows(
    db_session: AsyncSession, monitoring: None
) -> None:
    org, _ = await make_org(db_session)
    await emit.enqueue_events(db_session, org.id, [activity()])
    await db_session.commit()
    assert not db_session.info.get(outbox._SESSION_KEY)
    assert await db_session.scalar(
        select(func.count(OutboxMessage.id)).where(OutboxMessage.available_at <= func.now())
    ) in (0, None)


@pytest.mark.parametrize("stage", ["flag", "build", "insert"])
async def test_a_failure_leaves_the_action_intact(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, monitoring: None, stage: str
) -> None:
    org, user = await make_org(db_session)
    await db_session.commit()

    async def broken(*_: Any, **__: Any) -> Any:
        # A real database error, so that the surrounding transaction is at stake.
        await db_session.execute(sa.text("SELECT * FROM no_such_table"))

    def build() -> list[ActivityEventPayload]:
        if stage == "build":
            raise RuntimeError(SECRET)
        return [activity()]

    if stage == "flag":
        monkeypatch.setattr(gate._flags, "is_enabled", broken)
    if stage == "insert":
        monkeypatch.setattr(emit, "enqueue_events", broken)
    logged: list[dict[str, Any]] = []
    monkeypatch.setattr(emit, "_logger", SimpleNamespace(warning=lambda _, **kw: logged.append(kw)))
    before = _failures("chat")
    user.display_name = "Changed by the action"
    assert not await emit.emit(db_session, organization_id=org.id, source="chat", build=build)
    await db_session.commit()
    await db_session.refresh(user)
    assert user.display_name == "Changed by the action"
    assert _failures("chat") == before + 1
    assert SECRET not in repr(logged) and logged[0]["error_type"]


# --- detached (MCP) ---------------------------------------------------------------------


async def test_detached_events_are_written_in_the_background(
    db_session: AsyncSession, monitoring: None
) -> None:
    one, _ = await make_org(db_session)
    two, _ = await make_org(db_session)
    await db_session.commit()
    emitter = detached.DetachedEmitter(factory_of(db_session))
    await emitter.drain()  # nothing to wait for
    for index in range(3):
        assert emitter.submit(one.id, lambda index=index: activity(f"m:{index}"))
        assert emitter.submit(two.id, lambda index=index: activity(f"n:{index}"))
    await emitter.close()
    assert len(await queued_events(db_session, one.id)) == 3
    assert len(await queued_events(db_session, two.id)) == 3


async def test_detached_drops_when_off_full_or_broken(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    await db_session.commit()
    emitter = detached.DetachedEmitter(factory_of(db_session))
    assert emitter.submit(org.id, activity)  # not known yet: looked up in the background
    await emitter.drain()
    assert not emitter.submit(org.id, activity)  # known to be off
    assert await queued_events(db_session, org.id) == []

    gate.remember(org.id, True)
    monkeypatch.setattr(settings, "ai_security_detached_buffer_size", 1)
    before = _failures("mcp")
    assert emitter.submit(org.id, activity)
    assert not emitter.submit(org.id, activity)
    await emitter.drain()
    assert _failures("mcp") == before + 1

    def no_database() -> Any:
        raise RuntimeError("down")

    broken = detached.DetachedEmitter(no_database)
    assert broken.submit(org.id, activity)
    await broken.drain()
    assert _failures("mcp") == before + 2


async def test_close_does_not_hold_up_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    emitter = detached.DetachedEmitter()

    async def slow(*_: Any) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(emitter, "_write", slow)
    gate.remember(org := uuid4(), True)
    before = _failures("mcp")
    emitter.submit(org, activity)
    await emitter.close(timeout=0.01)
    assert _failures("mcp") == before + 1
    monkeypatch.setattr(detached, "detached_emitter", detached.DetachedEmitter())
    await lifespan.close_activity_emitter()


async def test_a_cancelled_writer_does_not_stop_the_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def slow(*_: Any) -> None:
        await asyncio.sleep(60)

    for finished in (True, False):  # cancelled before the shutdown, or during it
        emitter = detached.DetachedEmitter()
        monkeypatch.setattr(emitter, "_write", slow)
        gate.remember(org := uuid4(), True)
        emitter.submit(org, activity)
        assert emitter._task is not None
        await asyncio.sleep(0)
        emitter._task.cancel()
        if finished:
            await asyncio.wait({emitter._task})
        await emitter.close()
        assert emitter._task.cancelled()


# --- sources ----------------------------------------------------------------------------


def _spec(name: str, effect: ToolEffectPolicy = ToolEffectPolicy.read_only) -> ToolSpec:
    return ToolSpec(
        name=name,
        description="A tool used by these tests.",
        capability="documents.read",
        effect_policy=effect,
        required_roles=["member"],
    )


def _call(spec: ToolSpec, org: UUID | str, **values: Any) -> ToolCall:
    fields: dict[str, Any] = {
        "run_id": str(uuid4()),
        "tool_name": spec.name,
        "organization_id": str(org),
        "user_id": str(uuid4()),
        "arguments": {},
    }
    if spec.effect_policy is ToolEffectPolicy.side_effect:
        fields["idempotency_key"] = "idem-12345"
    return ToolCall(**{**fields, **values})


def _result(call: ToolCall, code: ToolErrorCode | None = None, **output: Any) -> ToolResult:
    return ToolResult(
        call_id=call.call_id,
        tool_name=call.tool_name,
        success=code is None,
        output=None if code else output,
        error=ToolError(code=code, safe_message="safe") if code else None,
        latency_ms=1,
    )


def test_tool_kinds() -> None:
    write = ToolEffectPolicy.side_effect
    kinds = {
        sources.tool_kind(_spec("documents.search")).value,
        sources.tool_kind(_spec("documents.reindex", write)).value,
        sources.tool_kind(_spec("documents.delete", write)).value,
        sources.tool_kind(_spec("external_mcp.crm.remove_contact", write)).value,
    }
    assert kinds == {"tool_read", "tool_write", "tool_delete"}


def test_tool_event_keeps_ids_only(monkeypatch: pytest.MonkeyPatch) -> None:
    spec = _spec("documents.search")
    documents = [uuid4() for _ in range(3)]
    call = _call(spec, uuid4(), arguments={"query": SECRET, "document_id": str(documents[0])})
    result = _result(
        call,
        items=[{"document_id": str(documents[1]), "text": SECRET, "nested": [["x"]]}, SECRET],
        document_ids=[str(documents[2]), str(documents[0]), SECRET],
    )
    event = sources.tool_event(spec, call, result)
    assert set(event.document_ids) == set(documents) and event.document_count == 3
    assert SECRET not in event.model_dump_json()
    assert event.agent_run_id == UUID(call.run_id) and event.surface == "api"
    monkeypatch.setattr(sources, "_MAX_NODES", 1)
    assert sources.tool_event(spec, call, _result(call, items=[{"document_id": "x"}])).outcome


def test_tool_outcomes_and_external_servers() -> None:
    spec = _spec("external_mcp.crm.create_note", ToolEffectPolicy.side_effect)
    call = _call(spec, uuid4(), surface="mcp")
    denied = sources.tool_event(spec, call, _result(call, ToolErrorCode.budget_exceeded))
    assert denied.outcome == "denied" and denied.destination_type == "mcp_server"
    assert denied.destination_id == "crm" and denied.audience_kind == "external"
    assert denied.surface == "mcp" and denied.agent_run_id is None
    failed = sources.tool_event(spec, call, _result(call, ToolErrorCode.internal_error))
    assert failed.outcome == "failed"


async def test_tool_activity_is_recorded_for_the_principals_organization(
    db_session: AsyncSession, monitoring: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _ = await make_org(db_session)
    other, _ = await make_org(db_session)
    await db_session.commit()
    spec = _spec("documents.search")
    call = _call(spec, other.id)

    async def record(session: Any, principal: Any, result: ToolResult) -> bool:
        return await sources.emit_tool_activity(
            session, spec=spec, call=call, result=result, principal=principal
        )

    assert await record(db_session, _principal(org.id), _result(call))
    assert len(await queued_events(db_session, org.id)) == 1
    assert await queued_events(db_session, other.id) == []
    assert not await record(db_session, _principal("none"), _result(call))
    assert not await record(db_session, _principal(org.id, "evaluation"), _result(call))
    waiting = _result(call, ToolErrorCode.approval_required)
    assert not await record(db_session, _principal(org.id), waiting)

    emitter = detached.DetachedEmitter(factory_of(db_session))
    monkeypatch.setattr(sources, "detached_emitter", emitter)
    await db_session.commit()
    assert await record(None, _principal(other.id), _result(call))
    await emitter.drain()
    assert len(await queued_events(db_session, other.id)) == 1


def test_values_named_in_the_module_exist_in_the_agent_enums() -> None:
    assert ToolEffectPolicy(sources._READ_ONLY) and ToolSurface(sources._MCP)
    codes = {*sources._DENIED_CODES, sources._APPROVAL_REQUIRED}
    assert codes <= {code.value for code in ToolErrorCode}


def test_surfaces() -> None:
    assert sources.surface_of("slack_bot") == "bot"
    assert sources.surface_of("api_key") == sources.surface_of("service_account") == "api"
    assert sources.surface_of("app") == "web"


async def test_a_bot_reply_without_an_answer_is_not_a_send(db_session: AsyncSession) -> None:
    assert not await sources.emit_bot_send(
        db_session,
        organization_id=uuid4(),
        installation_id=uuid4(),
        channel_id=None,
        chat_session_id=None,
        chat_message_id=None,
        delivered=True,
    )
