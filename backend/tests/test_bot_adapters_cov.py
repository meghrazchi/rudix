from __future__ import annotations

import hashlib
import hmac
import json
from time import time
from urllib.parse import urlencode

import pytest
from fastapi import HTTPException, Request
from pydantic import SecretStr

from app.core.config import settings
from app.domains.bots.services import adapters as mod
from app.domains.bots.services.adapters import BotAskEvent, SlackBotAdapter, TeamsBotAdapter


def _request(headers: dict[str, str] | None = None) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
        }
    )


def _slack_signature(secret: str, timestamp: str, body: bytes) -> str:
    base = b"v0:" + timestamp.encode() + b":" + body
    return "v0=" + hmac.new(secret.encode(), base, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ helpers


def test_safe_parse_json_rejects_bad_payloads() -> None:
    assert mod._safe_parse_json(b"") == {}
    assert mod._safe_parse_json(b'{"a":1}') == {"a": 1}
    for body, code in ((b"{nope", "invalid_payload"), (b"[1]", "invalid_payload")):
        with pytest.raises(HTTPException) as exc:
            mod._safe_parse_json(body)
        assert exc.value.status_code == 400 and exc.value.detail["code"] == code


def test_source_scope_from_payload() -> None:
    assert mod._source_scope_from_payload({}) is None
    direct = mod._source_scope_from_payload({"source_scope": {"mode": "all"}})
    assert direct is not None and direct.mode == "all"
    nested = mod._source_scope_from_payload(
        {"metadata": {"source_scope": {"mode": "collections", "collection_ids": ["c1"]}}}
    )
    assert nested is not None and nested.collection_ids == ["c1"]
    with pytest.raises(HTTPException) as exc:
        mod._source_scope_from_payload({"source_scope": "all"})
    assert exc.value.detail["code"] == "invalid_source_scope"


def test_text_cleaning_and_inline_scope_flags() -> None:
    assert mod._clean_text(None) == "" and mod._clean_text(" x ") == "x"
    assert mod._clean_question("<@U123ABC>   hello there") == "hello there"
    assert mod._as_payload_dict("nope") == {}

    question, scope, docs = mod._question_scope_from_text(
        "<@U1> what is leave --collection c1 --document d1 policy --collection c1 --document d2"
    )
    assert question == "what is leave policy"
    assert scope is not None and scope.mode == "collections" and scope.collection_ids == ["c1"]
    assert docs == ("d1", "d2")

    only_docs = mod._question_scope_from_text("q --document d9")
    assert only_docs == ("q", None, ("d9",))
    assert mod._question_scope_from_text("plain question") == ("plain question", None, ())


# ------------------------------------------------------------------ slack


def test_slack_verification_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = SlackBotAdapter()
    body = b"payload"
    monkeypatch.setattr(settings, "bot_slack_signing_secret", None)
    adapter.verify_request(_request(), body)  # no secret configured: accepted

    monkeypatch.setattr(settings, "bot_slack_signing_secret", SecretStr("s3cret"))
    now = str(int(time()))
    good = {
        "x-slack-request-timestamp": now,
        "x-slack-signature": _slack_signature("s3cret", now, body),
    }
    adapter.verify_request(_request(good), body)

    cases = [
        ({}, "invalid_signature"),
        ({"x-slack-request-timestamp": "abc", "x-slack-signature": "v0=x"}, "invalid_signature"),
        ({"x-slack-request-timestamp": now}, "invalid_signature"),
        (
            {
                "x-slack-request-timestamp": "1000",
                "x-slack-signature": _slack_signature("s3cret", "1000", body),
            },
            "stale_signature",
        ),
        (
            {
                "x-slack-request-timestamp": now,
                "x-slack-signature": _slack_signature("wrong", now, body),
            },
            "invalid_signature",
        ),
    ]
    for headers, code in cases:
        with pytest.raises(HTTPException) as exc:
            adapter.verify_request(_request(headers), body)
        assert exc.value.status_code == 401 and exc.value.detail["code"] == code
    # tampered body fails with the otherwise valid signature
    with pytest.raises(HTTPException):
        adapter.verify_request(_request(good), b"tampered")


@pytest.mark.asyncio
async def test_slack_parses_slash_command_form() -> None:
    form = urlencode(
        {
            "team_id": "T1",
            "user_id": "U1",
            "enterprise_id": "E1",
            "channel_id": "C1",
            "text": "policy? --collection c9",
            "response_url": "https://hooks.slack.test/x",
            "trigger_id": "trig",
            "command": "/rudix",
            "thread_ts": "1.2",
        }
    ).encode()
    event = await SlackBotAdapter().parse_event(
        _request({"content-type": "application/x-www-form-urlencoded"}), form
    )
    assert isinstance(event, BotAskEvent)
    assert (event.external_workspace_id, event.external_user_id, event.external_tenant_id) == (
        "T1",
        "U1",
        "E1",
    )
    assert event.question == "policy?" and event.source_scope is not None
    assert event.source_scope.collection_ids == ["c9"]
    assert event.response_url == "https://hooks.slack.test/x" and event.event_id == "trig"
    assert event.raw_event_type == "/rudix" and event.thread_id == "1.2"

    bare = await SlackBotAdapter().parse_event(
        _request({"content-type": "application/x-www-form-urlencoded"}),
        urlencode({"team_id": "T", "user_id": "U", "text": "q"}).encode(),
    )
    assert isinstance(bare, BotAskEvent) and bare.raw_event_type == "slash_command"
    assert bare.channel_id is None and bare.response_url is None


@pytest.mark.asyncio
async def test_slack_parses_events_and_url_verification() -> None:
    adapter = SlackBotAdapter()
    challenge = await adapter.parse_event(
        _request(), json.dumps({"type": "url_verification", "challenge": "abc"}).encode()
    )
    assert challenge == {"challenge": "abc"}

    payload = {
        "type": "event_callback",
        "team_id": "T1",
        "event_id": "Ev1",
        "event": {"user": "U1", "text": "<@UBOT> hello", "channel": "C1", "ts": "9.9"},
        "source_scope": {"mode": "all"},
    }
    event = await adapter.parse_event(_request(), json.dumps(payload).encode())
    assert isinstance(event, BotAskEvent)
    assert event.question == "hello" and event.thread_id == "9.9" and event.event_id == "Ev1"
    assert event.source_scope is not None and event.source_scope.mode == "all"
    assert event.raw_event_type == "event_callback" and event.channel_id == "C1"

    flat = await adapter.parse_event(
        _request(), json.dumps({"team_id": "T", "user_id": "U", "text": "x"}).encode()
    )
    assert isinstance(flat, BotAskEvent) and flat.external_user_id == "U"
    with pytest.raises(HTTPException):
        await adapter.parse_event(_request(), b"not json")


# ------------------------------------------------------------------ teams


def test_teams_verification(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = TeamsBotAdapter()
    monkeypatch.setattr(settings, "bot_teams_shared_secret", None)
    adapter.verify_request(_request(), b"")
    monkeypatch.setattr(settings, "bot_teams_shared_secret", SecretStr("shared"))
    adapter.verify_request(_request({"authorization": "Bearer shared"}), b"")
    for header in ("Bearer nope", "Basic shared", ""):
        headers = {"authorization": header} if header else {}
        with pytest.raises(HTTPException) as exc:
            adapter.verify_request(_request(headers), b"")
        assert exc.value.status_code == 401 and exc.value.detail["code"] == "invalid_signature"


@pytest.mark.asyncio
async def test_teams_parse_activity_and_flat_payload() -> None:
    adapter = TeamsBotAdapter()
    activity = {
        "type": "message",
        "id": "act-1",
        "text": "<@U1> where is policy? --document d5",
        "serviceUrl": "https://smba.test/",
        "channelId": "msteams",
        "replyToId": "reply-1",
        "from": {"aadObjectId": "aad-1", "id": "29:xyz"},
        "conversation": {"id": "19:conv"},
        "channelData": {"tenant": {"id": "tenant-1"}, "team": {"id": "team-1"}},
    }
    event = await adapter.parse_event(_request(), json.dumps(activity).encode())
    assert isinstance(event, BotAskEvent)
    assert event.external_user_id == "aad-1" and event.external_tenant_id == "tenant-1"
    assert event.external_team_id == "team-1" and event.external_workspace_id == "tenant-1"
    assert event.question == "where is policy?" and event.document_ids == ("d5",)
    assert event.conversation_id == "19:conv" and event.activity_id == "reply-1"
    assert event.thread_id == "19:conv" and event.service_url == "https://smba.test/"
    assert event.raw_event_type == "message"

    flat = await adapter.parse_event(
        _request(),
        json.dumps(
            {
                "tenant_id": "t",
                "team_id": "tm",
                "user_id": "u",
                "text": "q",
                "source_scope": {"mode": "all"},
            }
        ).encode(),
    )
    assert isinstance(flat, BotAskEvent)
    assert (flat.external_workspace_id, flat.external_team_id, flat.external_user_id) == (
        "t",
        "tm",
        "u",
    )
    assert flat.source_scope is not None and flat.conversation_id is None

    fallback = await adapter.parse_event(
        _request(),
        json.dumps(
            {"channelData": {"tenantId": "ct"}, "from": {"id": "29:x"}, "text": "q"}
        ).encode(),
    )
    assert isinstance(fallback, BotAskEvent)
    assert fallback.external_tenant_id == "ct" and fallback.external_user_id == "29:x"
