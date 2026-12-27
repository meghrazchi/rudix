"""The checkpoint for content that leaves Rudix (1.9.0, R19-07): decisions, history, D28."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_ai_security_engine_r19_03 import World

from app.application.ai_security import gate, outbound_content, outbound_guard
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.outbound_guard import (
    BLOCKED,
    NEEDS_APPROVAL,
    UNCHECKED,
    Decision,
    Verdict,
    check,
)
from app.application.ai_security.outbound_texts import ready
from app.core.config import settings
from app.models.agent import AgentRun
from app.models.ai_content import ConfidenceBand, ContentDetector
from tests.ai_content_support import topic_config
from tests.ai_outbound_support import (
    MAIL,
    SSN,
    add_policy,
    checks_counted,
    fake_topics,
    guard_audit,
)
from tests.ai_security_support import activity, factory_of, make_org, queued_events, stored_events

pytestmark = pytest.mark.both_dialects
CLEAN = "The office closes at six."
SECRET = f"The number is {SSN}."


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.forget_all()
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    yield
    gate.forget_all()


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    world = await World(db_session).build()
    rows = await outbound_guard_policies(world)
    for row in rows:  # each test sets the policies it is about
        row.enabled = False
    await db_session.commit()
    return world


async def outbound_guard_policies(world: World) -> list[Any]:
    from app.application.ai_security import detection

    return await detection.organization_policies(world.session, detection._policies, world.org_id)


async def _check(world: World, *texts: str, **values: Any) -> Verdict:
    fields = {
        "kind": "share",
        "actor_user_id": world.user_id,
        "chat_session_id": world.chat.id,
        **values.pop("event", {}),
    }
    options = {"point": "share", "session_factory": factory_of(world.session), **values}
    verdict = await check(
        world.session, world.org_id, activity(**fields), ready(texts or (SECRET,)), **options
    )
    await world.session.commit()
    assert verdict is not None
    return verdict


# --- decisions --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "can_wait", "decision", "code"),
    [
        ("record", False, Decision.allow, None),
        ("alert", False, Decision.allow, None),
        ("block", True, Decision.block, "content_blocked"),
        ("require_approval", True, Decision.require_approval, None),
        ("require_approval", False, Decision.block, "content_needs_approval"),
    ],
)
async def test_what_a_policy_decides(
    world: World, action: str, can_wait: bool, decision: Decision, code: str | None
) -> None:
    policy = await add_policy(world.session, world.org_id, action=action)
    verdict = await _check(world, SECRET, can_wait=can_wait)
    assert verdict.decision is decision and verdict.unchecked is False
    assert verdict.event.output_finding_count == 1
    assert verdict.refused is (decision is Decision.block)
    if code is not None:
        assert verdict.code == code
        assert verdict.message == (BLOCKED if code == "content_blocked" else NEEDS_APPROVAL)
    assert verdict.policy_ids == ((policy.id,) if decision is not Decision.allow else ())
    assert (await _check(world, CLEAN, can_wait=can_wait)).decision is Decision.allow


async def test_block_wins_over_an_approval(world: World) -> None:
    await add_policy(world.session, world.org_id, action="require_approval")
    await add_policy(world.session, world.org_id, action="block")
    verdict = await _check(world, can_wait=True)
    assert verdict.refused and len(verdict.policy_ids) == 2


@pytest.mark.parametrize(
    "values",
    [{"enabled": False}, {"applies_to": "agents"}, {"thresholds": {"min_findings": 2}}],
)
async def test_policies_that_do_not_concern_the_text(world: World, values: dict[str, Any]) -> None:
    await add_policy(world.session, world.org_id, **values)
    assert (await _check(world)).decision is Decision.allow


@pytest.mark.isolation
async def test_another_organizations_policies_and_detectors_do_not_count(world: World) -> None:
    other, _ = await make_org(world.session)
    await add_policy(world.session, other.id)
    world.session.add(
        ContentDetector(
            organization_id=other.id,
            name="Word",
            kind="keywords",
            config={"terms": ["office"], "min_count": 1, "within_words": None},
        )
    )
    await add_policy(world.session, world.org_id)
    assert (await _check(world, CLEAN)).event.output_finding_count == 0
    assert not (await _check(world, CLEAN)).refused


async def test_a_refusal_is_recorded_without_the_text(world: World) -> None:
    policy = await add_policy(world.session, world.org_id)
    before = checks_counted("share", "blocked")
    await _check(world, SECRET, request_id="rid")
    (event,) = await queued_events(world.session, world.org_id)
    assert (event.outcome, event.output_finding_count) == ("denied", 1)
    (row,) = await guard_audit(world.session, world.org_id)
    assert row.action == "ai_security.outbound.blocked" and row.metadata_json["request_id"] == "rid"
    assert row.metadata_json["policy_ids"] == [str(policy.id)]
    assert SSN not in json.dumps(row.metadata_json) + event.model_dump_json()
    assert checks_counted("share", "blocked") == before + 1
    # A refused attempt opens an issue as well, once it is stored.
    await world.process()
    (issue,) = await world.issues()
    assert issue.detector == "sensitive_output" and issue.policy_id == policy.id
    (stored,) = await stored_events(world.session, world.org_id)
    assert stored.output_finding_count == 1


async def test_a_lost_audit_row_changes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(session: AsyncSession, **_: Any) -> None:
        await session.execute(text("SELECT * FROM no_such_table"))

    await add_policy(world.session, world.org_id)
    monkeypatch.setattr(outbound_guard._audit, "record", broken)
    assert (await _check(world)).refused
    assert len(await queued_events(world.session, world.org_id)) == 1
    monkeypatch.setattr(outbound_guard, "load_plan", broken)
    assert not (await _check(world, delivery=False)).refused  # still open, no exception


async def test_a_plain_pass_leaves_no_record(world: World) -> None:
    await add_policy(world.session, world.org_id)
    await _check(world, CLEAN)
    assert await guard_audit(world.session, world.org_id) == []
    assert await queued_events(world.session, world.org_id) == []


async def test_a_refusal_of_a_denied_event_without_a_check_opens_nothing(world: World) -> None:
    await add_policy(world.session, world.org_id)
    await world.act("tool_write", tool_name="documents.update", outcome="denied")
    await world.process()
    assert await world.issues() == []


# --- personal data ----------------------------------------------------------------------


async def test_personal_data_is_replaced_where_the_text_can_change(world: World) -> None:
    await add_policy(
        world.session, world.org_id, thresholds={"redact_personal_data": True}, action="block"
    )
    answer = f"Write to {MAIL} [1]."
    verdict = await _check(world, answer, point="bot", changeable=answer)
    assert verdict.redacted is not None and MAIL not in verdict.redacted
    assert verdict.redacted.endswith("[1].") and verdict.redacted.startswith("Write to ")
    assert verdict.decision is Decision.allow and verdict.event.output_finding_count == 0
    # What cannot be changed (a file name of the source list) still counts.
    held = await _check(world, answer, f"{SSN}.txt", point="bot", changeable=answer)
    assert held.refused and held.redacted is None and held.event.output_finding_count == 1
    # A share shows stored text, so the action applies.
    assert (await _check(world, answer)).refused
    (row, *_) = await guard_audit(world.session, world.org_id)
    assert row.action == "ai_security.outbound.redacted"


async def test_nothing_is_replaced_without_the_setting(world: World) -> None:
    await add_policy(world.session, world.org_id, action="record")
    assert (await _check(world, SECRET, changeable=SECRET)).redacted is None


# --- topics -----------------------------------------------------------------------------


async def _topic(world: World) -> ContentDetector:
    row = ContentDetector(
        organization_id=world.org_id, name="Layoffs", kind="topic", config=topic_config()
    )
    world.session.add(row)
    await world.session.commit()
    return row


async def test_topics_are_asked_for_only_when_a_policy_could_stop_the_action(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    matcher = fake_topics(monkeypatch)
    topic = await _topic(world)
    await add_policy(world.session, world.org_id)
    recorded = await add_policy(world.session, world.org_id, "restricted_topic", action="record")
    assert not (await _check(world, "The layoffs start.")).refused and matcher.calls == 0
    recorded.action = "block"
    await world.session.commit()
    verdict = await _check(world, "The layoffs start.")
    assert verdict.refused and verdict.policy_ids == (recorded.id,)
    assert verdict.event.restricted_topic_ids == [topic.id]
    assert verdict.event.high_confidence_topic_ids == [topic.id]


@pytest.mark.parametrize(
    "values",
    [{"band": ConfidenceBand.medium, "confirmed": False}, {"count": 0, "error": "timeout"}],
)
async def test_a_topic_that_cannot_be_confirmed_is_undecided(
    world: World, monkeypatch: pytest.MonkeyPatch, values: dict[str, Any]
) -> None:
    fake_topics(monkeypatch, **values)
    await _topic(world)
    policy = await add_policy(world.session, world.org_id, "restricted_topic")
    outside = await _check(world, "The layoffs start.")
    assert outside.refused and outside.unchecked and outside.message == UNCHECKED
    assert outside.policy_ids == (policy.id,)
    inside = await _check(world, "The layoffs start.", delivery=False)
    assert inside.decision is Decision.allow and inside.unchecked
    policy.action = "require_approval"
    await world.session.commit()
    assert not (await _check(world, "The layoffs start.")).refused


# --- history ----------------------------------------------------------------------------


async def test_what_was_read_a_moment_ago_counts_before_it_is_stored(world: World) -> None:
    """A run reads two customers and sends in the same second: no worker ran in between, and
    the last read is not even committed."""
    policy = await add_policy(world.session, world.org_id, "cross_scope_exposure")
    run = AgentRun(
        organization_id=world.org_id, user_id=world.user_id, status="running", objective="Go"
    )
    world.session.add(run)
    await world.session.commit()
    subject = {"agent_run_id": run.id, "chat_session_id": None, "actor_user_id": world.user_id}
    sending = {"kind": "send", **subject}
    await world.act("tool_read", world.acme_doc, **subject)
    assert not (await _check(world, CLEAN, event=sending)).refused
    reading = activity(kind="tool_read", documents=[world.globex_doc.id], **subject)
    await enqueue_events(world.session, world.org_id, [reading])
    verdict = await _check(world, CLEAN, event=sending)
    assert verdict.refused and verdict.policy_ids == (policy.id,)
    elsewhere = await _check(
        world, CLEAN, event={"actor_user_id": uuid4(), "chat_session_id": None}
    )
    assert not elsewhere.refused


async def test_stored_history_counts_too(world: World) -> None:
    await world.act("retrieve", world.acme_doc)
    await world.process()
    await world.act("retrieve", world.globex_doc)
    await add_policy(world.session, world.org_id, "cross_scope_exposure")
    assert (await _check(world, CLEAN)).refused


async def test_sensitive_content_read_a_moment_ago_and_sent_to_many(world: World) -> None:
    policy = await add_policy(world.session, world.org_id, "broad_sharing")
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.session.commit()
    subject = {"chat_session_id": None, "actor_user_id": world.user_id}
    sending = {"kind": "send", "audience_kind": "public", **subject}
    await world.act("retrieve", world.globex_doc, **subject)
    assert not (await _check(world, CLEAN, event=sending)).refused
    await world.act("retrieve", world.acme_doc, **subject)
    verdict = await _check(world, CLEAN, event=sending)
    assert verdict.refused and verdict.policy_ids == (policy.id,)


async def test_a_stored_builtin_detector_can_be_switched_off(world: World) -> None:
    world.session.add(
        ContentDetector(
            organization_id=world.org_id,
            name="Personal data",
            kind="builtin_pii",
            config={},
            enabled=False,
        )
    )
    await add_policy(world.session, world.org_id)
    assert not (await _check(world, SECRET)).refused


# --- failures (D28) ---------------------------------------------------------------------


def _slow_patterns(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    def slow(*_: Any, **__: Any) -> list[Any]:
        time.sleep(seconds)
        return []

    monkeypatch.setattr(outbound_content, "run_text_detectors", slow)


async def test_a_real_timeout_holds_deliveries_and_nothing_else(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = await add_policy(world.session, world.org_id)
    # Room for the reads; the detectors then take longer than what is left.
    monkeypatch.setattr(settings, "ai_security_inline_timeout_ms", 700)
    _slow_patterns(monkeypatch, 1.2)
    ticks = 0

    async def beat() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    heart = asyncio.create_task(beat())
    started = time.monotonic()
    outside = await _check(world)
    assert time.monotonic() - started < 1.1 and ticks > 10  # in time, and off the event loop
    heart.cancel()
    assert outside.refused and outside.unchecked and outside.code == "content_unchecked"
    inside = await _check(world, delivery=False)
    assert inside.decision is Decision.allow and inside.unchecked
    policy.action = "require_approval"
    await world.session.commit()
    assert not (await _check(world)).refused
    # The rows of one transaction have the same time, so they come in any order.
    actions = [row.action for row in await guard_audit(world.session, world.org_id)]
    assert sorted(actions) == [
        "ai_security.outbound.unchecked_allowed",
        "ai_security.outbound.unchecked_allowed",
        "ai_security.outbound.unchecked_blocked",
    ]


async def test_a_broken_detector_is_undecided_for_its_policy_only(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = ContentDetector(
        organization_id=world.org_id, name="Broken", kind="regex", config={"pattern": "("}
    )
    world.session.add(broken)
    exposure = await add_policy(world.session, world.org_id, "cross_scope_exposure")
    assert (await _check(world, CLEAN)).decision is Decision.allow
    await add_policy(world.session, world.org_id)
    verdict = await _check(world, CLEAN)
    assert verdict.refused and verdict.unchecked and exposure.id not in verdict.policy_ids
    assert verdict.event.output_finding_count is None  # not checked, instead of zero
    # A finding of another detector is enough to decide.
    assert (await _check(world, SECRET)).code == "content_blocked"


async def test_a_failure_before_the_policies_are_known_holds_deliveries(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(session: AsyncSession, *_: Any, **__: Any) -> Any:
        await session.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(outbound_guard, "load_plan", broken)
    world.chat.title = "Kept"  # the caller's own pending change survives the failure
    assert (await _check(world)).refused
    assert not (await _check(world, delivery=False)).refused
    title = await world.session.scalar(
        text("SELECT title FROM chat_sessions WHERE id = :id").bindparams(
            id=world.chat.id
            if world.session.bind.dialect.name == "postgresql"
            else world.chat.id.hex
        )
    )
    assert title == "Kept"


async def test_no_time_at_all(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ai_security_inline_timeout_ms", 0)
    assert (await _check(world, CLEAN)).unchecked


async def test_an_unknown_flag_holds_deliveries(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("down")

    monkeypatch.setattr(gate._flags, "is_enabled", broken)
    assert (await _check(world)).refused
    assert not (await _check(world, delivery=False)).refused


async def test_a_failing_policy_is_not_skipped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored evaluation skips a detector that fails; the guard must not."""
    policy = await add_policy(world.session, world.org_id)
    from app.domains.ai_security.detectors.content import SensitiveOutput

    def broken(*_: Any) -> Any:
        raise ValueError("bug")

    monkeypatch.setattr(SensitiveOutput, "evaluate", broken)
    verdict = await _check(world)
    assert verdict.refused and verdict.unchecked and verdict.policy_ids == (policy.id,)


# --- off --------------------------------------------------------------------------------


async def test_nothing_runs_with_the_flag_off(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_policy(world.session, world.org_id)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", False)

    async def never(*_: Any, **__: Any) -> Any:
        raise AssertionError("ran with the flag off")

    monkeypatch.setattr(outbound_guard, "load_plan", never)
    event = activity(kind="share")
    for _ in range(2):  # the flag is looked up once, then remembered
        assert await check(world.session, world.org_id, event, never, point="share") is None
    monkeypatch.setattr(gate._flags, "is_enabled", never)
    assert await check(None, world.org_id, event, never, point="share") is None


async def test_a_session_of_its_own(world: World) -> None:
    await add_policy(world.session, world.org_id)
    verdict = await check(
        None,
        world.org_id,
        activity(kind="generate", actor_user_id=world.user_id),
        ready([SECRET]),
        point="answer",
        session_factory=factory_of(world.session),
    )
    assert verdict is not None and verdict.refused
    assert len(await guard_audit(world.session, world.org_id)) == 1


async def test_the_server_gets_the_time_that_is_left() -> None:
    """The statements sent on PostgreSQL; ``test_ai_outbound_pg_r19_07`` runs them."""
    sent: list[dict[str, Any]] = []

    class Session:
        def get_bind(self) -> Any:
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        @asynccontextmanager
        async def begin_nested(self) -> AsyncIterator[None]:
            yield

        async def scalar(self, _: Any) -> str:
            return "17s"

        async def execute(self, statement: Any) -> None:
            sent.append(statement.compile().params)

    deadline = outbound_content.Deadline()
    async with outbound_content.bounded_reads(Session(), deadline):  # type: ignore[arg-type]
        assert 0 < int(sent[0]["set_config_3"]) <= settings.ai_security_inline_timeout_ms
    assert sent[1]["set_config_3"] == "17s"
