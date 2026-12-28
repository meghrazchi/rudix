"""Restricted topics on stored activity: a step apart from the detection (1.9.0, R19-05)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as Ns
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_ai_security_engine_r19_03 import World

from app.application.ai_security import activity_topics, detection, dispatch, gate, topic_matching
from app.application.ai_security import topic_tagging as tagging
from app.application.ai_security.activity_sources import (
    emit_agent_answer,
    emit_chat_activity,
    tool_event,
)
from app.application.ai_security.answer_topics import TopicRefusal
from app.application.ai_security.emit import enqueue_events
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.metrics import registry as metrics
from app.domains.agents.schemas import ToolCall, ToolEffectPolicy, ToolResult, ToolSpec, ToolSurface
from app.domains.ai_security.content.engine import Detection
from app.models.agent import AgentRun
from app.models.ai_activity import AiSecurityEngineState
from app.models.ai_content import ContentDetector
from app.models.chat import ChatMessage, ChatRole, ChatSession
from tests.ai_content_support import fake_models, topic_config
from tests.ai_security_support import (
    activity,
    factory_of,
    make_chat,
    make_document,
    make_org,
    queued_events,
    stored_events,
)

pytestmark = pytest.mark.both_dialects
LAYOFFS = "The layoffs start on Monday."


@pytest.fixture(autouse=True)
def _scans_on(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[None]:
    gate.forget_all()
    if "postgres" in request.node.name:
        # All sessions of these tests share one connection, which takes one query at a time.
        monkeypatch.setattr(activity_topics, "_PARALLEL_CHECKS", 1)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", True)
    monkeypatch.setattr(settings, "cache_enabled", False)
    yield
    gate.forget_all()
    topic_matching.forget_references()


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await World(db_session).build()


async def _topic(session: AsyncSession, org_id: UUID, **values: Any) -> ContentDetector:
    row = ContentDetector(
        organization_id=org_id,
        name=f"Layoffs {uuid4().hex[:6]}",
        kind="topic",
        config=topic_config(),
        **values,
    )
    session.add(row)
    await session.commit()
    return row


async def _tag(world: World, **values: Any) -> tagging.Progress:
    return await tagging.tag_batch(
        world.org_id, session_factory=factory_of(world.session), **values
    )


async def _state(world: World) -> tuple[int, int]:
    state = await world.state()
    return state.topics_sequence, state.processed_sequence


async def _topics(world: World) -> dict[str, tuple[list[str], list[str]]]:
    return {
        event.idempotency_key: (event.restricted_topic_ids, event.high_confidence_topic_ids)
        for event in await stored_events(world.session, world.org_id)
    }


def _value(name: str, **labels: str) -> float:
    return metrics.get_sample_value(name, labels) or 0.0


async def _ask(
    session: AsyncSession, chat: ChatSession, question: str, answer: str, *, minute: int
) -> ChatMessage:
    asked = datetime(2026, 12, 20, 12, minute, tzinfo=UTC)
    user, assistant = ChatRole.user.value, ChatRole.assistant.value
    replied = ChatMessage(
        chat_session_id=chat.id,
        role=assistant,
        content=answer,
        created_at=asked + timedelta(seconds=1),
    )
    session.add_all(
        [
            ChatMessage(chat_session_id=chat.id, role=user, content=question, created_at=asked),
            replied,
        ]
    )
    await session.flush()
    return replied


async def test_events_get_the_topics_of_their_question_and_answer(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    session, chat = world.session, world.chat
    detector = await _topic(session, world.org_id)
    refused = await _ask(session, chat, "When do the layoffs start?", "Not available.", minute=1)
    vague = await _ask(session, chat, "Lunch?", "A restructuring is planned.", minute=2)
    lunch = await _ask(session, chat, "Lunch?", "At noon.", minute=3)
    run = AgentRun(
        organization_id=world.org_id,
        user_id=world.user_id,
        status="completed",
        objective="Sum it up",
        outcome_json={"answer": "Fine.", "citations": [{"snippet": LAYOFFS}, {}]},
    )
    session.add(run)
    await session.flush()
    for key, values in {
        "high": {"chat_message_id": refused.id},
        "medium": {"chat_message_id": vague.id},
        "none": {"chat_message_id": lunch.id},
        "session": {"chat_session_id": chat.id, "kind": "share"},
        "nothing": {},
        "run": {"agent_run_id": run.id, "kind": "generate"},
        "tool": {"agent_run_id": run.id, "kind": "tool_read"},
        "gone": {"chat_message_id": uuid4()},
    }.items():
        await enqueue_events(session, world.org_id, [activity(key, **values)])
    await session.commit()
    await world.process()
    # Stored and evaluated; topics come later and hold nothing back.
    assert await _state(world) == (0, 8)
    assert await _tag(world) == "idle"
    assert await _state(world) == (8, 8)
    topic = [str(detector.id)]
    assert await _topics(world) == {
        "high": (topic, topic),
        "medium": (topic, []),
        "none": ([], []),
        "session": (topic, topic),
        "nothing": ([], []),
        "run": (topic, topic),
        "tool": ([], []),
        "gone": ([], []),
    }
    assert await _tag(world) == "idle"  # redelivery


@pytest.mark.isolation
async def test_another_organizations_texts_are_never_read(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    vectors, _ = fake_models(monkeypatch)
    org, user = await make_org(world.session)
    document = await make_document(world.session, org, user)
    chat, message = await make_chat(world.session, org, user, [document], snippet=LAYOFFS)
    run = AgentRun(organization_id=org.id, user_id=user.id, status="completed", objective=LAYOFFS)
    world.session.add(run)
    await world.session.flush()
    await _topic(world.session, world.org_id)
    for kind, values in {
        "retrieve": {"chat_message_id": message.id},
        "share": {"chat_session_id": chat.id},
        "generate": {"agent_run_id": run.id, "chat_session_id": None},
    }.items():
        await world.act(kind, **values)
    await world.process()
    assert await _tag(world) == "idle"
    assert vectors.calls == [] and await _state(world) == (3, 3)


async def test_an_event_whose_message_is_gone_has_no_topics(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    await _topic(world.session, world.org_id)
    await world.act("retrieve", chat_message_id=uuid4())
    await world.process()
    assert await _tag(world) == "idle" and await _state(world) == (1, 1)


async def test_cited_passages_count(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_models(monkeypatch)
    detector = await _topic(world.session, world.org_id)
    _, message = await make_chat(
        world.session, world.org, world.user, [world.acme_doc], snippet=LAYOFFS
    )
    await enqueue_events(world.session, world.org_id, [activity("a", chat_message_id=message.id)])
    await world.session.commit()
    await world.process()
    await _tag(world)
    assert (await _topics(world))["a"][0] == [str(detector.id)]


@pytest.mark.parametrize("flag", [False, True])
async def test_without_flag_or_topics_the_step_has_nothing_to_do(
    world: World, monkeypatch: pytest.MonkeyPatch, flag: bool
) -> None:
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", flag)
    if not flag:
        await _topic(world.session, world.org_id)
    vectors, _ = fake_models(monkeypatch)
    assert await _tag(world) == "idle"  # no state row yet
    await world.act("retrieve", chat_message_id=world.message.id)
    await world.process()
    assert await _state(world) == (1, 1) and vectors.calls == []


async def test_a_backlog_is_passed_over_when_the_topics_are_gone(world: World) -> None:
    detector = await _topic(world.session, world.org_id)
    await world.act("retrieve", chat_message_id=world.message.id)
    await world.process()
    detector.enabled = False
    await world.session.commit()
    assert await _state(world) == (0, 1)
    assert await _tag(world) == "idle"
    assert await _state(world) == (1, 1)


async def test_a_slow_or_broken_model_holds_back_nothing_else(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 7: detection finds its issues while no topic can be matched."""

    async def slow(request: Any) -> Any:
        await asyncio.sleep(60)

    vectors, _ = fake_models(monkeypatch)
    monkeypatch.setattr(vectors, "embed", slow)
    monkeypatch.setattr(settings, "ai_security_topic_tag_budget_seconds", 1)
    await _topic(world.session, world.org_id)
    before = _value("rudix_ai_security_topic_errors_total", reason="timeout")
    await world.act("retrieve", world.acme_doc, chat_message_id=world.message.id)
    await world.exposure()
    started = asyncio.get_running_loop().time()
    await world.process()
    assert [issue.detector for issue in await world.issues()] == ["cross_scope_exposure"]
    assert await _tag(world) == "stuck"
    assert asyncio.get_running_loop().time() - started < 30
    assert await _state(world) == (0, 4)
    assert _value("rudix_ai_security_topic_errors_total", reason="timeout") > before
    # Old enough: the event keeps no topics, and the step goes on.
    given_up = _value("rudix_ai_security_topic_events_total", outcome="given_up")
    later = datetime.now(UTC) + timedelta(hours=2)
    assert await _tag(world, now=later) == "idle"
    assert await _state(world) == (4, 4)
    assert _value("rudix_ai_security_topic_events_total", outcome="given_up") >= given_up + 1


async def test_a_matcher_that_ignores_the_time_is_cut_off(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stuck(*_: Any, **__: Any) -> Any:
        await asyncio.sleep(60)

    monkeypatch.setattr(activity_topics, "match_topics", stuck)
    monkeypatch.setattr(activity_topics, "_GRACE_SECONDS", 0.05)
    monkeypatch.setattr(settings, "ai_security_topic_tag_budget_seconds", 0)
    await _topic(world.session, world.org_id)
    await world.act("retrieve", chat_message_id=world.message.id)
    await world.process()
    assert await _tag(world) == "stuck"


async def test_events_before_a_failed_check_are_done(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _topic(world.session, world.org_id)
    _, broken = await make_chat(world.session, world.org, world.user)

    async def match(_: Any, specs: Any, segments: Any, **__: Any) -> Any:
        error = "failed" if len(segments) == 2 else None
        return [Detection(item.id, item.kind, 1, error=error) for item in specs]

    monkeypatch.setattr(activity_topics, "match_topics", match)
    for message in (world.message, broken, world.message):
        await world.act("retrieve", chat_message_id=message.id)
    await world.process()
    assert await _tag(world) == "idle" and await _state(world) == (1, 3)
    assert await _tag(world) == "stuck" and await _state(world) == (1, 3)


async def test_topics_found_later_open_issues_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    await world.policy("restricted_topic", enabled=True)
    await _topic(world.session, world.org_id)
    message = await _ask(world.session, world.chat, "Layoffs?", "No.", minute=1)
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.act("generate", chat_message_id=message.id)
    await world.act("share", world.acme_doc, audience_kind="public")
    await world.act("share", audience_kind="public")
    await world.process()
    (known,) = await world.issues()  # broad sharing of the document with findings
    assert (known.detector, known.event_count) == ("broad_sharing", 1)
    seen = known.last_seen_at
    await _tag(world)
    issues = {issue.detector: issue for issue in await world.issues()}
    assert set(issues) == {"broad_sharing", "restricted_topic"}
    assert await world.links(issues["restricted_topic"].id) == [1, 2, 3]
    # The third event had no document with findings: its topics make it sensitive.
    assert await world.links(issues["broad_sharing"].id) == [2, 3]
    assert issues["broad_sharing"].event_count == 2
    assert issues["broad_sharing"].last_seen_at >= seen


async def test_topics_of_an_older_event_do_not_turn_the_clock_back(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    monkeypatch.setattr(settings, "ai_security_topic_tag_batch_size", 1)
    await world.policy("restricted_topic", enabled=False)
    await _topic(world.session, world.org_id)
    message = await _ask(world.session, world.chat, "Layoffs?", "No.", minute=1)
    long_ago = datetime.now(UTC) - timedelta(hours=1)
    await world.act(
        "share", chat_message_id=message.id, audience_kind="public", occurred_at=long_ago
    )
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.act("share", world.acme_doc, audience_kind="public")
    await world.process()
    (issue,) = await world.issues()
    seen = issue.last_seen_at
    assert await _tag(world) == "more"
    (issue,) = await world.issues()
    assert await world.links(issue.id) == [1, 2]
    assert (issue.last_event_sequence, issue.last_seen_at) == (2, seen)


async def test_a_closed_issue_is_not_opened_again_by_late_topics(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    await world.policy("restricted_topic", enabled=False)
    await _topic(world.session, world.org_id)
    message = await _ask(world.session, world.chat, "Layoffs?", "No.", minute=1)
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.act("generate", chat_message_id=message.id)
    await world.act("share", world.acme_doc, audience_kind="public")
    await world.process()
    (issue,) = await world.issues()
    issue.status = "false_positive"
    await world.session.commit()
    await _tag(world)
    (only,) = await world.issues()
    assert (only.status, only.event_count) == ("false_positive", 1)


async def test_a_shared_session_carries_the_topics_of_everything_in_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 13: only the last messages of a session are read, but older events know."""
    fake_models(monkeypatch)
    monkeypatch.setattr(activity_topics, "_SESSION_ANSWERS", 1)
    detector = await _topic(world.session, world.org_id)
    message = await _ask(world.session, world.chat, "Layoffs?", "No.", minute=1)
    lunch = await _ask(world.session, world.chat, "Lunch?", "At noon.", minute=2)

    async def share(key: str) -> None:
        event = activity(key, kind="share", chat_session_id=world.chat.id)
        await enqueue_events(world.session, world.org_id, [event])
        await world.session.commit()

    await world.act("retrieve", chat_message_id=message.id)
    await share("same-batch")
    await world.act("retrieve", chat_message_id=lunch.id)
    await world.process()
    await _tag(world)
    await share("later")
    await world.process()
    await _tag(world)
    topic = [str(detector.id)]
    found = await _topics(world)
    assert found["same-batch"] == found["later"] == (topic, topic)
    assert sum(1 for matched, _ in found.values() if matched) == 3


async def test_the_step_works_in_batches_and_gives_way(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    monkeypatch.setattr(settings, "ai_security_topic_tag_batch_size", 2)
    await _topic(world.session, world.org_id)
    for _ in range(3):
        await world.act("retrieve", chat_message_id=world.message.id)
    await world.process()
    factory = factory_of(world.session)
    sent: list[UUID] = []
    now = datetime.now(UTC)

    async def claim(at: datetime) -> int:
        return await tagging.dispatch_untagged(sent.append, now=at, session_factory=factory)

    assert await claim(now) == 1 and sent == [world.org_id]
    assert _value("rudix_ai_security_untagged_events") == 3
    assert await claim(now + timedelta(seconds=5)) == 0  # leased
    updated = (await world.state()).updated_at
    assert await tagging.tag_organization(world.org_id, session_factory=factory) is True
    assert await _state(world) == (2, 3)

    async def busy(*_: Any, **__: Any) -> None:
        return None

    with monkeypatch.context() as patch:
        patch.setattr(tagging._activity, "lock_state", busy)
        assert await tagging.tag_organization(world.org_id, session_factory=factory) is False
    assert (await world.state()).topics_dispatched_at is None
    assert await claim(now + timedelta(seconds=5)) == 1
    assert await tagging.tag_organization(world.org_id, session_factory=factory) is False
    state = await world.state()
    assert (state.topics_sequence, state.topics_dispatched_at) == (3, None)
    # Topics say nothing about how long the evaluation waits.
    assert state.updated_at == updated
    assert await claim(now) == 0 and _value("rudix_ai_security_untagged_events") == 0


async def test_a_faster_worker_wins(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    await _topic(world.session, world.org_id)
    await world.act("retrieve", chat_message_id=world.message.id)
    await world.process()
    original = tagging.find_topics

    async def overtaken(*args: Any, **kwargs: Any) -> Any:
        state = await world.session.get(AiSecurityEngineState, world.org_id)
        assert state is not None
        state.topics_sequence = 1
        await world.session.commit()
        return await original(world.org_id, (), set(), session_factory=None)  # type: ignore[arg-type]

    monkeypatch.setattr(tagging, "find_topics", overtaken)
    assert await _tag(world) == "idle"
    assert await _state(world) == (1, 1)


async def test_a_busy_organization_is_picked_up_again_soon(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lock may be held by the topic step, which evaluates nothing."""
    await world.exposure()
    factory = factory_of(world.session)
    await dispatch.dispatch_waiting(lambda _: None, session_factory=factory)
    assert (await world.state()).dispatched_at is not None

    async def busy(*_: Any, **__: Any) -> None:
        return None

    with monkeypatch.context() as patch:
        patch.setattr(detection._activity, "lock_state", busy)
        assert await world.process() is False
    assert (await world.state()).dispatched_at is None


# --- what refused answers say about themselves (findings 9 and 15) ----------------------


def _principal(world: World, provider: str = "app") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(world.user_id),
        organization_id=str(world.org_id),
        email=None,
        roles=["admin"],
        auth_provider=provider,
    )


async def test_a_refused_chat_answer_names_its_topics(world: World) -> None:
    one, two = uuid4(), uuid4()
    refusal = TopicRefusal(True, ("rule",), (one, two), (one,))
    for guard, expected in ((Ns(refusal=refusal), ([one, two], [one])), (None, ([], []))):
        ctx = Ns(
            request=Ns(
                organization_id=world.org_id, user_id=world.user_id, principal=_principal(world)
            ),
            config=Ns(topic_guard=guard, checked_answer=None),
            ids=Ns(assistant_message_id=uuid4(), chat_session_id=world.chat.id),
            retrieval=Ns(selected_chunks=[]),
            generation=Ns(citations=[]),
        )
        assert await emit_chat_activity(ctx, world.session, enabled=True)  # type: ignore[arg-type]
        events = (await queued_events(world.session, world.org_id))[-3:]
        assert [(item.restricted_topic_ids, item.high_confidence_topic_ids) for item in events] == [
            expected
        ] * 3
    await world.session.commit()
    await world.process()
    stored = await _topics(world)
    assert sum(1 for matched, high in stored.values() if len(matched) == 2 and len(high) == 1) == 3


async def test_an_agent_answer_is_recorded_with_its_documents_and_topics(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    topic, run_id = uuid4(), uuid4()
    grounding = {"restricted_topic_ids": [str(topic), "no id"], "high_confidence_topic_ids": None}

    async def answer(output: Any, provider: str = "app") -> bool:
        return await emit_agent_answer(
            world.session,
            organization_id=world.org_id,
            principal=_principal(world, provider),
            run_id=run_id,
            output=output,
            citations=[{"document_id": str(world.acme_doc.id)}],
        )

    assert not await answer({}, "evaluation")
    assert await answer({"grounding": grounding})
    (event,) = await queued_events(world.session, world.org_id)
    assert (event.kind, event.agent_run_id, event.document_count) == ("generate", run_id, 1)
    assert event.restricted_topic_ids == [topic] and event.high_confidence_topic_ids == []


@pytest.mark.parametrize(
    ("name", "output", "expected"),
    [
        ("answer_from_context", {"grounding": {"restricted_topic_ids": None}}, 0),
        ("answer_from_context", {"grounding": "x"}, 0),
        ("answer_from_context", {"grounding": {"restricted_topic_ids": [str(uuid4())]}}, 1),
        # An external server may not name topics.
        ("external_mcp.crm.read", {"grounding": {"restricted_topic_ids": [str(uuid4())]}}, 0),
    ],
)
def test_only_own_tools_name_topics(name: str, output: Any, expected: int) -> None:
    spec = ToolSpec(
        name=name,
        description="A tool of this test.",
        capability="documents.read",
        effect_policy=ToolEffectPolicy.read_only,
        required_roles=["viewer"],
        surfaces=[ToolSurface.api],
    )
    call = ToolCall(
        call_id="call-1",
        run_id=str(uuid4()),
        tool_name=name,
        organization_id=str(uuid4()),
        user_id=str(uuid4()),
        surface=ToolSurface.api,
        arguments={},
    )
    result = ToolResult(call_id="call-1", tool_name=name, success=True, output=output)
    assert len(tool_event(spec, call, result).restricted_topic_ids) == expected
