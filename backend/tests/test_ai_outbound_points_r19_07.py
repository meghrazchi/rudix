# ruff: noqa: I001
"""Every exit asks the outbound guard and keeps its answer (1.9.0, R19-07)."""

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_b2_support import make_world, run_pipeline
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, outbound_guard, outbound_points
from app.application.ai_security.outbound_guard import BLOCKED, UNCHECKED
from app.application.ai_security.outbound_texts import (
    SharedSession,
    content_of,
    leaves,
    shared_answer,
)
from app.application.ai_security.shared_links import shown_until
from app.application.chat.pipeline.stages.generate import resolve_stream_mode
from app.core.config import settings
from app.domains.bots.schemas.bots import BotAskResponse, BotCitationLinkResponse
from app.domains.bots.services.adapters import BotAskEvent
from app.domains.bots.services.delivery import BotDeliveryResult
from app.domains.bots.services.rendering import SOURCES_HEADING
from app.interfaces.http import bots as bots_http
from app.models.chat import ChatMessage
from app.models.chat_share import ChatShare
from app.models.feature_flags import OrgFeatureFlagOverride
from tests import test_agent_runs_api_cov as runs
from tests import test_answer_shares_f259 as shares
from tests import test_bots_api as bots
from tests.ai_outbound_support import MAIL, SSN, add_policy, guard_audit
from tests.ai_security_support import factory_of, make_chat, make_document, queued_events

client = shares.client
agent_runs_client = runs.agent_runs_client
bot_client = bots.bot_client
SECRET = f"The number is {SSN}."


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    yield
    gate.forget_all()


async def _broken(*_: Any, **__: Any) -> Any:
    raise RuntimeError("down")


# --- share links ------------------------------------------------------------------------


async def _shared(session: AsyncSession, answer: str) -> tuple[Any, Any, Any, dict[str, str]]:
    org, user, _ = await shares._create_org_member(session)
    chat, _, message = await shares._create_session_and_messages(
        session, org_id=org.id, user_id=user.id, question="Q?", answer=answer
    )
    await session.commit()
    headers = shares._auth_header(shares._make_token(str(user.id), str(org.id)))
    return org, chat, message, headers


async def test_answer_and_chat_links_are_refused(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, chat, message, headers = await _shared(db_session, SECRET)
    urls = [f"/api/v1/chat/messages/{message.id}/shares", f"/api/v1/chat/sessions/{chat.id}/shares"]
    policy = await add_policy(db_session, org.id)
    for url in urls:
        refused = await client.post(url, json={}, headers=headers)
        assert refused.status_code == 403 and SSN not in refused.text
        assert refused.json()["detail"] == {"code": "content_blocked", "message": BLOCKED}
    events = await queued_events(db_session, org.id)
    assert [(e.destination_type, e.outcome, e.output_finding_count) for e in events] == [
        ("answer_share", "denied", 1),
        ("chat_share", "denied", 1),
    ]
    policy.action = "require_approval"
    await db_session.commit()
    waiting = await client.post(urls[0], json={}, headers=headers)
    assert waiting.status_code == 403
    assert waiting.json()["detail"]["code"] == "content_needs_approval"
    monkeypatch.setattr(outbound_guard, "load_plan", _broken)
    for url in urls:
        open_check = await client.post(url, json={}, headers=headers)
        assert open_check.status_code == 503
        assert open_check.json()["detail"] == {"code": "content_unchecked", "message": UNCHECKED}
    assert (await db_session.execute(select(ChatShare))).first() is None


async def test_a_chat_link_shows_only_what_was_checked(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org, chat, message, headers = await _shared(db_session, "Six o'clock.")
    await add_policy(db_session, org.id)
    url = f"/api/v1/chat/sessions/{chat.id}/shares"
    checked = (await client.post(url, json={}, headers=headers)).json()["token"]
    gate.forget_all()
    settings.feature_enable_ai_security_inline_guard = False
    unchecked = (await client.post(url, json={}, headers=headers)).json()["token"]
    db_session.add(
        ChatMessage(
            chat_session_id=chat.id,
            role="assistant",
            content=SECRET,
            created_at=message.created_at.replace(year=message.created_at.year + 1),
        )
    )
    await db_session.commit()
    pages = {
        token: await client.get(f"/api/v1/chat/shared/{token}", headers=headers)
        for token in (checked, unchecked)
    }
    assert all(page.status_code == 200 for page in pages.values()), pages[checked].text
    assert SSN not in pages[checked].text and "Six o'clock." in pages[checked].text
    assert SSN in pages[unchecked].text  # as before 1.9.0

    # The guard comes on: the old link stops at its first view, for good.
    gate.forget_all()
    settings.feature_enable_ai_security_inline_guard = True
    await client.get(f"/api/v1/chat/shared/{unchecked}", headers=headers)
    share = (
        await db_session.execute(
            select(ChatShare)
            .where(ChatShare.token == unchecked)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert share.content_until is not None
    page = await client.get(f"/api/v1/chat/shared/{unchecked}", headers=headers)
    assert SSN not in page.text and "Six o'clock." in page.text


async def test_an_old_chat_link_stops_when_the_organization_switched_the_guard_on(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, chat, _, _ = await _shared(db_session, "Six o'clock.")
    share = ChatShare(
        chat_session_id=chat.id,
        organization_id=org.id,
        shared_by_user_id=chat.user_id,
        token=uuid4().hex,
    )
    switched = datetime.now(UTC) - timedelta(days=3)
    switch = OrgFeatureFlagOverride(
        organization_id=org.id,
        flag_name=gate.INLINE_GUARD_FLAG,
        enabled=True,
        overridden_at=switched,
    )
    db_session.add_all([share, switch])
    await db_session.commit()

    async def broken(*_: Any) -> bool:
        raise RuntimeError("no database")

    with monkeypatch.context() as patch:
        patch.setattr(gate.inline_guard, "enabled", broken)
        assert await shown_until(db_session, share) == share.created_at
    until = await shown_until(db_session, share)
    assert until is not None and until.replace(tzinfo=UTC) == switched
    await db_session.refresh(share)
    assert await shown_until(db_session, share) == share.content_until


async def test_a_link_that_passed_a_failed_check_is_limited_too(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, chat, _, headers = await _shared(db_session, "Six o'clock.")
    await add_policy(db_session, org.id, action="require_approval")

    async def unread(*_: Any, **__: Any) -> Any:
        raise RuntimeError("no messages")

    monkeypatch.setattr(SharedSession, "__call__", unread)
    made = await client.post(f"/api/v1/chat/sessions/{chat.id}/shares", json={}, headers=headers)
    assert made.status_code == 201, made.text
    share = (await db_session.execute(select(ChatShare))).scalar_one()
    assert share.content_until is not None


async def test_the_shared_text_is_what_the_page_shows(db_session: AsyncSession) -> None:
    org, user, _ = await shares._create_org_member(db_session)
    document = await make_document(db_session, org, user, filename="pay.txt")
    _, message = await make_chat(db_session, org, user, [document], snippet="Cited words")
    await db_session.commit()
    texts = await shared_answer(db_session, org.id, message.id)()
    assert list(texts) == ["", "An answer.", "Cited words", "pay.txt"]


async def test_a_trace_link(
    agent_runs_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, org, _, headers = await runs._login(db_session)
    running = await runs._run(db_session, user, org, status="running")
    done = await runs._run(db_session, user, org, status="completed")

    async def share(run: Any) -> Any:
        return await agent_runs_client.post(
            f"{runs.RUNS}/{run.id}/trace/share", headers=headers, json={}
        )

    early = await share(running)
    assert early.status_code == 409 and early.json()["detail"]["code"] == "run_not_finished"
    assert (await share(done)).status_code == 200
    seen: list[str] = []
    check = outbound_points.check

    async def watched(session: Any, org_id: UUID, event: Any, texts: Any, **kwargs: Any) -> Any:
        async def load() -> Any:
            seen.extend(await texts())
            return [SECRET]

        return await check(session, org_id, event, load, **kwargs)

    monkeypatch.setattr(outbound_points, "check", watched)
    await add_policy(db_session, org.id)
    refused = await share(done)
    assert refused.status_code == 403 and "Obj" in seen, "the trace itself is read"


# --- bots -------------------------------------------------------------------------------


def _answer(text: str, *labels: str) -> BotAskResponse:
    if labels:
        text += SOURCES_HEADING + "\n".join(f"[{i}] {name}" for i, name in enumerate(labels, 1))
    return BotAskResponse(
        ok=True,
        provider="slack",
        text=text,
        message_id=str(uuid4()),
        citations=[_citation(label) for label in labels],
    )


def _citation(label: str) -> BotCitationLinkResponse:
    return BotCitationLinkResponse.model_construct(label=label)


@pytest.fixture
async def bot(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Any:
    org, _, member = await bots._seed_org_user(db_session)
    installation = await bots._seed_installation_and_mapping(
        db_session, organization=org, user=member
    )
    await db_session.commit()
    posted: list[BotAskResponse] = []
    world = SimpleNamespace(org_id=org.id, installation=installation, posted=posted, answer=None)

    async def ask(*_: Any, **__: Any) -> BotAskResponse:
        return world.answer

    async def deliver(*, response: BotAskResponse, **_: Any) -> BotDeliveryResult:
        posted.append(response)
        return BotDeliveryResult(delivered=True, provider="slack", target="C")

    monkeypatch.setattr(bots_http._ask_service, "handle_ask_event", ask)
    monkeypatch.setattr(bots_http._delivery_service, "deliver_response", deliver)
    return world


EVENT = BotAskEvent(
    provider="slack",
    external_workspace_id="T-BOT",
    external_user_id="U-BOT",
    channel_id="C-BOT",
    question="q",
)


async def _sync(session: AsyncSession, answer: BotAskResponse) -> BotAskResponse:
    # The pipeline remembers the flag before an answer exists.
    return await bots_http._record_inline_answer(
        session, event=EVENT, response=answer, request_id="r"
    )


async def test_a_bot_never_posts_a_refused_answer(db_session: AsyncSession, bot: Any) -> None:
    await add_policy(db_session, bot.org_id)
    for answer in (_answer(SECRET), _answer("Fine.", f"{SSN}.txt")):
        bot.answer = answer
        await bots_http._process_and_deliver_event(db_session, EVENT, "r")
        for given in (bot.posted.pop(), await _sync(db_session, answer)):
            assert given.ok is False and given.text == BLOCKED and given.message_id is None
            assert given.error is not None and given.error.code == "content_blocked"
            assert SSN not in given.model_dump_json()
    events = await queued_events(db_session, bot.org_id)
    assert {event.outcome for event in events} == {"denied"}


async def test_a_bot_answer_without_personal_data(db_session: AsyncSession, bot: Any) -> None:
    await add_policy(
        db_session, bot.org_id, action="record", thresholds={"redact_personal_data": True}
    )
    bot.answer = _answer(f"Write to {MAIL} [1].", "contacts.txt")
    await bots_http._process_and_deliver_event(db_session, EVENT, "r")
    (posted,) = bot.posted
    assert MAIL not in posted.text and "[1]." in posted.text
    assert posted.text.endswith(SOURCES_HEADING + "[1] contacts.txt")
    assert posted.citations == bot.answer.citations
    (sent,) = await queued_events(db_session, bot.org_id)
    assert (sent.outcome, sent.output_finding_count) == ("succeeded", 0)
    assert (await _sync(db_session, bot.answer)).text == posted.text


async def test_a_clean_bot_answer_is_posted_unchanged(db_session: AsyncSession, bot: Any) -> None:
    await add_policy(db_session, bot.org_id)
    bot.answer = _answer("Fine.")
    await bots_http._process_and_deliver_event(db_session, EVENT, "r")
    assert bot.posted == [bot.answer] and await _sync(db_session, bot.answer) == bot.answer
    error = BotAskResponse(ok=False, provider="slack", text="No access.")
    assert await outbound_points.check_bot_answer(
        db_session,
        organization_id=bot.org_id,
        installation_id=bot.installation.id,
        channel_id=None,
        response=error,
        request_id=None,
    ) == (error, None)


async def test_an_unknown_installation_or_a_failure_gives_no_answer(
    db_session: AsyncSession, bot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_policy(db_session, bot.org_id)

    async def unknown(*_: Any, **__: Any) -> None:
        return None

    for resolve in (unknown, _broken):
        monkeypatch.setattr(bots_http._ask_service, "resolve_installation", resolve)
        given = await _sync(db_session, _answer("Fine."))
        assert given.error is not None and given.error.code == "content_unchecked"


async def test_a_reply_without_an_installation_is_only_an_error(
    db_session: AsyncSession, bot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def unknown(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(bots_http._ask_service, "resolve_installation", unknown)
    bot.answer = BotAskResponse(ok=False, provider="slack", text="Not installed.")
    await bots_http._process_and_deliver_event(db_session, EVENT, "r")
    assert bot.posted == [bot.answer]
    # Removed while the question was answered: the reply address would still take the answer.
    gate.inline_guard.remember(bot.org_id, True)
    bot.answer = _answer("Fine.")
    await bots_http._process_and_deliver_event(db_session, EVENT, "r")
    assert bot.posted[1].error is not None and "Fine." not in bot.posted[1].text


# --- the chat itself --------------------------------------------------------------------


@pytest.fixture
def answers_checked(monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession) -> None:
    monkeypatch.setattr(settings, "ai_security_guard_chat_answers", True)
    monkeypatch.setitem(
        outbound_guard.check.__kwdefaults__, "session_factory", factory_of(db_session)
    )


async def test_a_chat_answer_is_withheld_or_cleaned(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, answers_checked: None
) -> None:
    world = await make_world(db_session, monkeypatch)
    org_id = world.organization.id
    first = await run_pipeline(db_session, world.principal)
    assert first.config.guard_answer and resolve_stream_mode(first) == "buffered"
    plain = first.generation.answer
    assert not first.generation.not_found and plain
    word = plain.split()[0].strip(".,")
    from app.models.ai_content import ContentDetector

    detector = ContentDetector(
        organization_id=org_id,
        name="Word",
        kind="keywords",
        config={"terms": [word], "min_count": 1, "within_words": None},
    )
    db_session.add(detector)
    policy = await add_policy(db_session, org_id)
    held = await run_pipeline(db_session, world.principal)
    assert held.generation.not_found and held.generation.citations == []
    assert held.verification.ai_policy_result.violated_rules == [f"outbound_policy:{policy.id}"]
    assert held.persist.assistant_message.content == held.generation.answer != plain
    generated = [e for e in await queued_events(db_session, org_id) if e.kind == "generate"]
    assert generated[-1].output_finding_count >= 1
    assert [row.action for row in await guard_audit(db_session, org_id)] == [
        "ai_security.outbound.blocked"
    ]


async def test_personal_data_in_a_chat_answer_is_replaced(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, answers_checked: None
) -> None:
    from app.application.ai_security import outbound_guard as guard

    world = await make_world(db_session, monkeypatch)
    await add_policy(
        db_session,
        world.organization.id,
        action="record",
        thresholds={"redact_personal_data": True},
    )
    search = guard.search

    async def personal(*args: Any) -> Any:
        found = await search(*args)
        found.personal = found.findings = 1
        return found

    monkeypatch.setattr(guard, "search", personal)
    monkeypatch.setattr(guard, "redact_pii", lambda text: (f"{text} [REDACTED]", 1))
    ctx = await run_pipeline(db_session, world.principal)
    assert ctx.generation.answer.endswith("[REDACTED]") and not ctx.generation.not_found
    assert ctx.persist.assistant_message.content == ctx.generation.answer
    assert ctx.generation.citations


async def test_the_chat_is_not_checked_without_its_setting(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    await add_policy(db_session, world.organization.id, thresholds={"min_findings": 1})
    monkeypatch.setattr(outbound_guard, "load_plan", _broken)
    ctx = await run_pipeline(db_session, world.principal)
    assert not ctx.config.guard_answer and not ctx.generation.not_found
    monkeypatch.setattr(settings, "ai_security_guard_chat_answers", True)
    # The flag went off after the turn began.
    ctx.config.guard_answer = True
    gate.inline_guard.remember(world.organization.id, False)
    from app.application.chat.pipeline.stages._topics import guard_answer

    answer = ctx.generation.answer
    await guard_answer(ctx)
    assert ctx.generation.answer == answer and ctx.config.checked_answer is None


# --- what counts as content -------------------------------------------------------------


def test_leaves_and_content() -> None:
    value = {"a": ["x", {"b": 5, "c": None}], "d": True, "e": ("y",)}
    assert leaves(value) == ["x", "5", "y", "a", "d", "e", "b", "c"]
    assert leaves([{"k": 1.5}, {"k": 2.0}, {"k": float("inf")}, str(uuid4())]) == ["2", "k"]
    ids = {"issue_id": str(uuid4()), "severity": "high", "detector": "broad_sharing"}
    assert content_of(ids) == []
    assert content_of({**ids, "answer": "Two words", "at": 7}) == ["Two words", "7"]
