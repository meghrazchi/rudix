# ruff: noqa: I001
"""One event per action on every surface (1.9.0, R19-02)."""

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_b2_support import QUESTION, make_world, run_pipeline
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import activity_sources, gate
from app.application.ai_security.detached import DetachedEmitter
from app.application.chat.pipeline.stages import persist
from app.core.config import settings
from app.domains.bots.schemas.bots import BotAskResponse
from app.domains.bots.services.adapters import BotAskEvent
from app.domains.bots.services.delivery import BotDeliveryResult
from app.interfaces.http import admin_webhooks, bots as bots_http
from app.models.bot import BotInstallation
from app.models.feature_flags import OrgFeatureFlagOverride
from app.models.webhook import Webhook
from tests import test_agent_runs_api_cov as runs
from tests import test_agent_tool_executor_cov2 as executor
from tests import test_answer_shares_f259 as shares
from tests import test_bots_api as bots
from tests import test_security_review_c1_egress as webhooks
from tests.ai_security_support import factory_of, make_chat, make_org, queued_events

client = shares.client
agent_runs_client = runs.agent_runs_client
bot_client = bots.bot_client
admin_client = webhooks.admin_client


@pytest.fixture(autouse=True)
def _monitoring(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    gate.forget_all()
    yield
    gate.forget_all()


# --- chat -------------------------------------------------------------------------------


async def test_an_answer_records_prompt_retrieval_and_generation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    events = await queued_events(db_session, world.organization.id)
    assert [event.kind for event in events] == ["prompt", "retrieve", "generate"]
    prompt, retrieve, generate = events
    documents = {document for document, _ in world.seeded.values()}
    assert set(retrieve.document_ids) == set(generate.document_ids) == documents
    assert prompt.document_ids == []
    for event in events:
        assert event.actor_user_id == world.user.id and event.surface == "web"
        assert event.chat_session_id == ctx.ids.chat_session_id
        assert event.chat_message_id == ctx.ids.assistant_message_id
        assert QUESTION not in event.model_dump_json()


async def test_a_cached_answer_records_what_it_cites(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    ctx.retrieval.selected_chunks = []
    ctx.ids.assistant_message_id = uuid4()
    assert await activity_sources.emit_chat_activity(ctx, db_session, enabled=True)
    await db_session.commit()
    again = (await queued_events(db_session, world.organization.id))[3:]
    assert again[1].kind == "retrieve" and again[1].document_ids == again[2].document_ids != []


async def test_chat_records_nothing_when_off_or_for_evaluations(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    db_session.add(
        OrgFeatureFlagOverride(
            organization_id=world.organization.id, flag_name=gate.FLAG_NAME, enabled=False
        )
    )
    await db_session.commit()
    ctx = await run_pipeline(db_session, world.principal)
    assert await queued_events(db_session, world.organization.id) == []
    replay = SimpleNamespace(
        request=SimpleNamespace(
            organization_id=world.organization.id,
            principal=SimpleNamespace(auth_provider="evaluation"),
        )
    )
    assert not await activity_sources.emit_chat_activity(replay, db_session, enabled=True)  # type: ignore[arg-type]
    assert ctx.ids.assistant_message_id is not None and persist.emit_chat_activity


# --- agent tools and MCP ----------------------------------------------------------------


@pytest.mark.parametrize("case", ["ok", "denied", "crash"])
async def test_every_tool_call_is_one_event(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    org, user = await make_org(db_session)
    await db_session.commit()
    monkeypatch.setattr(executor, "ORG", str(org.id))
    monkeypatch.setattr(executor, "USER", str(user.id))
    spec = executor._spec()

    async def handler(*_: Any, **__: Any) -> dict[str, Any]:
        if case == "crash":
            raise RuntimeError("secret detail")
        return {"document_id": str(uuid4())}

    tool, repo, _, _ = executor._executor(spec, handler)
    if case == "denied":
        repo.count = 99
    call = executor._call(spec)
    result = await tool.execute(session=db_session, call=call, principal=executor._principal())
    await db_session.commit()
    (event,) = await queued_events(db_session, org.id)
    outcome = {"ok": "succeeded", "denied": "denied", "crash": "failed"}[case]
    assert event.outcome == outcome and result.success is (case == "ok")
    assert event.kind == "tool_read" and event.agent_run_id == UUID(call.run_id)
    assert event.document_count == (1 if case == "ok" else 0)


async def test_mcp_calls_are_recorded_without_a_session(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await make_org(db_session)
    await db_session.commit()
    monkeypatch.setattr(executor, "ORG", str(org.id))
    monkeypatch.setattr(executor, "USER", str(user.id))
    emitter = DetachedEmitter(factory_of(db_session))
    monkeypatch.setattr(activity_sources, "detached_emitter", emitter)

    async def handler(*_: Any, **__: Any) -> dict[str, Any]:
        return {}

    tool, *_ = executor._executor(executor._spec(), handler)
    await tool.execute(
        session=None, call=executor._call(executor._spec()), principal=executor._principal()
    )
    await emitter.drain()
    (event,) = await queued_events(db_session, org.id)
    assert event.kind == "tool_read" and event.actor_user_id == user.id


# --- share links ------------------------------------------------------------------------


async def test_answer_and_chat_shares(client: AsyncClient, db_session: AsyncSession) -> None:
    org, user, _ = await shares._create_org_member(db_session)
    session, _, answer = await shares._create_session_and_messages(
        db_session, org_id=org.id, user_id=user.id, question="Q?", answer="Answer text."
    )
    await db_session.commit()
    headers = shares._auth_header(shares._make_token(str(user.id), str(org.id)))
    url = f"/api/v1/chat/messages/{answer.id}/shares"
    open_link = await client.post(url, json={}, headers=headers)
    named = await client.post(
        url,
        json={"access_mode": "specific_users", "allowed_user_ids": [str(user.id)]},
        headers=headers,
    )
    chat = await client.post(f"/api/v1/chat/sessions/{session.id}/shares", json={}, headers=headers)
    assert {open_link.status_code, named.status_code, chat.status_code} == {201}
    events = await queued_events(db_session, org.id)
    assert [(e.destination_type, e.audience_kind, e.audience_size) for e in events] == [
        ("answer_share", "organization", None),
        ("answer_share", "users", 1),
        ("chat_share", "organization", None),
    ]
    assert [e.destination_id for e in events] == [
        r.json()["share_id"] for r in (open_link, named, chat)
    ]
    dumped = "".join(event.model_dump_json() for event in events)
    assert all(r.json()["token"] not in dumped for r in (open_link, named, chat))
    assert {e.kind for e in events} == {"share"} and {e.actor_user_id for e in events} == {user.id}


async def test_a_trace_share_is_public(
    agent_runs_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, _, headers = await runs._login(db_session)
    run = await runs._run(db_session, user, org, status="completed")
    response = await agent_runs_client.post(
        f"{runs.RUNS}/{run.id}/trace/share", headers=headers, json={}
    )
    assert response.status_code == 200, response.text
    (event,) = await queued_events(db_session, org.id)
    assert (event.destination_type, event.audience_kind) == ("agent_trace_share", "public")
    assert event.agent_run_id == run.id and response.json()["token"] not in event.model_dump_json()


# --- bots -------------------------------------------------------------------------------


async def _installation(session: AsyncSession) -> tuple[Any, Any, BotInstallation]:
    org, _, member = await bots._seed_org_user(session)
    return (
        org,
        member,
        await bots._seed_installation_and_mapping(session, organization=org, user=member),
    )


async def test_a_delivered_bot_answer_is_a_send(db_session: AsyncSession) -> None:
    org, member, installation = await _installation(db_session)
    chat, message = await make_chat(db_session, org, member)
    await db_session.commit()
    event = BotAskEvent(
        provider="slack",
        external_workspace_id="T-BOT",
        external_user_id="U-BOT",
        channel_id="C-BOT",
        question="q",
    )
    response = SimpleNamespace(ok=True, chat_session_id=str(chat.id), message_id=str(message.id))
    for delivered in (True, False):  # a redelivery adds nothing
        await bots_http._record_delivery_result(
            db_session,
            installation=installation,
            event=event,
            response=response,
            delivery=BotDeliveryResult(delivered=delivered, provider="slack", target="C"),
            request_id="rid",
        )
        await db_session.commit()
    (sent,) = await queued_events(db_session, org.id)
    assert sent.kind == "send" and sent.surface == "bot" and sent.outcome == "succeeded"
    assert sent.destination_id == f"{installation.id}:C-BOT"


async def test_the_synchronous_bot_answer_is_a_send(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, member, installation = await _installation(db_session)
    chat, message = await make_chat(db_session, org, member)
    await db_session.commit()
    event = BotAskEvent(
        provider="slack", external_workspace_id="T-BOT", external_user_id="U-BOT", question="q"
    )
    answer = BotAskResponse(
        ok=True,
        provider="slack",
        text="A.",
        chat_session_id=str(chat.id),
        message_id=str(message.id),
    )
    nothing = answer.model_copy(update={"message_id": None})
    await bots_http._record_inline_answer(db_session, event=event, response=nothing, request_id="r")
    assert await queued_events(db_session, org.id) == []
    for _ in range(2):
        await bots_http._record_inline_answer(
            db_session, event=event, response=answer, request_id="r"
        )
    (sent,) = await queued_events(db_session, org.id)
    assert sent.destination_id == f"{installation.id}:direct"

    async def unknown(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(bots_http._ask_service, "resolve_installation", unknown)
    await bots_http._record_inline_answer(db_session, event=event, response=answer, request_id="r")
    assert len(await queued_events(db_session, org.id)) == 1

    # The question is answered already: a database error here must not become a 500.
    async def broken(session: AsyncSession, **_: Any) -> None:
        await session.execute(text("SELECT * FROM no_such_table"))

    monkeypatch.setattr(bots_http._ask_service, "resolve_installation", broken)
    org_id = org.id
    await bots_http._record_inline_answer(db_session, event=event, response=answer, request_id="r")
    assert len(await queued_events(db_session, org_id)) == 1


# --- webhooks ---------------------------------------------------------------------------


@pytest.mark.parametrize(("status_code", "outcome"), [(200, "succeeded"), (500, "failed")])
async def test_a_webhook_delivery_is_a_send(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    outcome: str,
) -> None:
    org, headers = await webhooks._seed_admin(db_session)
    webhook = Webhook(
        organization_id=org.id,
        name="Hook",
        url="https://hooks.example.com/x",
        secret_prefix="whsec_testprefix",
        secret_hash="a" * 64,
        event_types=["document.indexed"],
        status="active",
        retry_policy={"max_attempts": 3, "backoff_seconds": 30},
    )
    db_session.add(webhook)
    await db_session.commit()

    async def post(*_: Any, **__: Any) -> Any:
        return SimpleNamespace(
            status_code=status_code, text="ok", is_success=status_code < 400, content=b"ok"
        )

    monkeypatch.setattr(admin_webhooks, "guarded_post", post)
    response = await admin_client.post(f"/api/v1/admin/webhooks/{webhook.id}/test", headers=headers)
    assert response.status_code == 200, response.text
    (event,) = await queued_events(db_session, org.id)
    assert (event.kind, event.outcome, event.audience_kind) == ("send", outcome, "external")
    assert event.destination_id == str(webhook.id)
