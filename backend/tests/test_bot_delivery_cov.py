from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.egress_guard import EgressBlockedError
from app.domains.bots.schemas.bots import BotAskResponse
from app.domains.bots.services import delivery as mod
from app.domains.bots.services.adapters import BotAskEvent
from app.domains.bots.services.credential_vault import BotCredentialVault
from app.domains.bots.services.delivery import BotDeliveryService
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.models.bot import BotInstallation

_REAL = httpx.AsyncClient


def _transport(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _REAL(*args, **kwargs)

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)
    return seen


def _vault() -> BotCredentialVault:
    return BotCredentialVault(cipher=CredentialCipher(secret="bot-secret", key_id="k1"))


def _installation(provider: str = "slack") -> BotInstallation:
    return BotInstallation(
        provider=provider,
        external_workspace_id="T",
        external_tenant_id="",
        external_team_id="",
        display_name="Bot",
        status="enabled",
        default_source_scope_json={},
        config_json={},
    )


async def _with_token(
    session: AsyncSession, provider: str = "slack", token: str = "xoxb-secret"
) -> BotInstallation:
    inst = _installation(provider)
    await _vault().store_bot_token(
        _FakeSession(), installation=inst, bot_token=token, scopes=["chat:write", "chat:write", " "]
    )
    return inst


class _FakeSession:
    def add(self, obj: Any) -> None:
        return None

    async def flush(self) -> None:
        return None

    async def refresh(self, obj: Any) -> None:
        return None


def _response(**kw: Any) -> BotAskResponse:
    base: dict[str, Any] = {
        "ok": True,
        "provider": "slack",
        "response_type": "in_channel",
        "text": "answer",
        "thread_id": "1.2",
    }
    base.update(kw)
    return BotAskResponse(**base)


def _event(**kw: Any) -> BotAskEvent:
    base: dict[str, Any] = {
        "provider": "slack",
        "external_workspace_id": "T",
        "external_user_id": "U",
        "question": "q",
    }
    base.update(kw)
    return BotAskEvent(**base)


@pytest.mark.asyncio
async def test_unsupported_provider_is_not_delivered() -> None:
    out = await BotDeliveryService(credential_vault=_vault()).deliver_response(
        installation=None, event=_event(provider="discord"), response=_response()
    )
    assert out.delivered is False and out.error_code == "unsupported_provider"


@pytest.mark.asyncio
async def test_slack_response_url_posts_ephemeral_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _transport(monkeypatch, lambda r: httpx.Response(200, text="ok"))
    out = await BotDeliveryService(credential_vault=_vault()).deliver_response(
        installation=None,
        event=_event(response_url="https://hooks.slack.test/r/1"),
        response=_response(),
    )
    assert out.delivered is True and out.target == "response_url" and out.status_code == 200
    body = httpx.Response(200, content=seen[0].content).json()
    assert body == {
        "response_type": "in_channel",
        "text": "answer",
        "unfurl_links": False,
        "unfurl_media": False,
        "thread_ts": "1.2",
    }
    assert "authorization" not in seen[0].headers


@pytest.mark.asyncio
async def test_slack_chat_post_message_flow(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = BotDeliveryService(credential_vault=_vault())
    inst = await _with_token(db_session)

    missing = await svc.deliver_response(installation=None, event=_event(), response=_response())
    assert missing.error_code == "missing_delivery_target"
    no_channel = await svc.deliver_response(installation=inst, event=_event(), response=_response())
    assert no_channel.error_code == "missing_delivery_target"
    no_token = await svc.deliver_response(
        installation=_installation(), event=_event(channel_id="C1"), response=_response()
    )
    assert no_token.error_code == "missing_bot_token"

    seen = _transport(monkeypatch, lambda r: httpx.Response(200, json={"ok": True}))
    ok = await svc.deliver_response(
        installation=inst, event=_event(channel_id="C1", thread_id="9.9"), response=_response()
    )
    assert ok.delivered is True and ok.target == "chat.postMessage"
    assert seen[0].headers["authorization"] == "Bearer xoxb-secret"
    body = httpx.Response(200, content=seen[0].content).json()
    assert body["channel"] == "C1" and body["thread_ts"] == "9.9"

    _transport(
        monkeypatch, lambda r: httpx.Response(200, json={"ok": False, "error": "Not-In_Channel"})
    )
    failed = await svc.deliver_response(
        installation=inst, event=_event(channel_id="C1"), response=_response()
    )
    assert failed.delivered is False and failed.error_code == "not_in_channel"

    _transport(monkeypatch, lambda r: httpx.Response(200, text="not json"))
    non_json = await svc.deliver_response(
        installation=inst, event=_event(channel_id="C1"), response=_response()
    )
    assert non_json.delivered is True


@pytest.mark.asyncio
async def test_teams_reply_paths(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    svc = BotDeliveryService(credential_vault=_vault())
    inst = await _with_token(db_session, provider="teams", token="teams-token")
    event_kw: dict[str, Any] = {
        "provider": "teams",
        "service_url": "https://smba.test/emea/",
        "conversation_id": "19:abc@thread",
    }

    incomplete = await svc.deliver_response(
        installation=inst, event=_event(provider="teams"), response=_response(provider="teams")
    )
    assert incomplete.error_code == "missing_delivery_target"
    no_token = await svc.deliver_response(
        installation=_installation("teams"),
        event=_event(**event_kw),
        response=_response(provider="teams"),
    )
    assert no_token.error_code == "missing_bot_token"

    # Teams replies go through the egress guard (https only, checked and pinned address).
    seen: list[dict[str, Any]] = []
    blocked = False

    async def _guarded_post(url: str, **kwargs: Any) -> httpx.Response:
        seen.append({"url": url, **kwargs})
        if blocked:
            raise EgressBlockedError("address", "Target address is not allowed")
        return httpx.Response(201, json={})

    monkeypatch.setattr(mod, "guarded_post", _guarded_post)
    reply = await svc.deliver_response(
        installation=inst,
        event=_event(**event_kw, activity_id="act/1"),
        response=_response(provider="teams"),
    )
    assert reply.delivered is True and reply.target == "conversation.reply"
    assert seen[0]["url"] == (
        "https://smba.test/emea/v3/conversations/19%3Aabc%40thread/activities/act%2F1"
    )
    assert seen[0]["target"] == "teams_reply"
    assert seen[0]["require_https"] is True
    assert seen[0]["headers"]["Authorization"] == "Bearer teams-token"
    assert seen[0]["json"]["type"] == "message"

    await svc.deliver_response(
        installation=inst, event=_event(**event_kw), response=_response(provider="teams")
    )
    assert seen[1]["url"].endswith("/v3/conversations/19%3Aabc%40thread/activities")

    # A serviceUrl the guard refuses yields a safe result instead of an exception.
    blocked = True
    refused = await svc.deliver_response(
        installation=inst, event=_event(**event_kw), response=_response(provider="teams")
    )
    assert refused.delivered is False
    assert refused.error_code == "delivery_target_blocked"
    assert refused.status_code is None


@pytest.mark.asyncio
async def test_transport_failures_are_safe_results(monkeypatch: pytest.MonkeyPatch) -> None:
    svc = BotDeliveryService(credential_vault=_vault(), timeout_seconds=1)
    kw: dict[str, Any] = {
        "installation": None,
        "event": _event(response_url="https://hooks.slack.test/x"),
        "response": _response(),
    }

    _transport(monkeypatch, lambda r: httpx.Response(500, text="secret upstream body"))
    rejected = await svc.deliver_response(**kw)
    assert rejected.delivered is False and rejected.error_code == "delivery_rejected"
    assert rejected.status_code == 500

    def unreachable(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=r)

    _transport(monkeypatch, unreachable)
    down = await svc.deliver_response(**kw)
    assert down.error_code == "delivery_unreachable" and down.status_code is None


def test_safe_slack_error_normalisation() -> None:
    assert mod._safe_slack_error(None) == "slack_delivery_failed"
    assert mod._safe_slack_error("   ") == "slack_delivery_failed"
    assert mod._safe_slack_error("Channel-Not-Found") == "channel_not_found"
    assert len(mod._safe_slack_error("x" * 200)) == 64
    assert mod._slack_message_payload(_response(thread_id=None)).get("thread_ts") is None


@pytest.mark.asyncio
async def test_credential_vault_roundtrip_metadata_and_tamper_detection() -> None:
    vault = _vault()
    inst = _installation()
    session = _FakeSession()
    assert vault.load_bot_token(inst) is None
    assert vault.metadata(inst).configured is False

    await vault.store_bot_token(
        session,  # type: ignore[arg-type]
        installation=inst,
        # Long enough that a random Fernet ciphertext cannot contain it by chance.
        bot_token="  plaintext-bot-token-value  ",
        scopes=["b", "a", "b", " "],
    )
    loaded = vault.load_bot_token(inst)
    assert loaded is not None and loaded.bot_token == "plaintext-bot-token-value"
    assert "plaintext-bot-token-value" not in (inst.encrypted_bot_token or "")
    meta = vault.metadata(inst)
    assert meta.configured is True and meta.fingerprint and meta.encryption_key_id == "k1"
    assert len(set(meta.scopes)) == len(meta.scopes) and " " not in meta.scopes

    wrong_provider = _installation("teams")
    wrong_provider.encrypted_bot_token = inst.encrypted_bot_token
    with pytest.raises(mod.BotCredentialError, match=r"could not be decrypted|mismatch"):
        BotCredentialVault(cipher=CredentialCipher(secret="other", key_id="k1")).load_bot_token(
            inst
        )
    with pytest.raises(mod.BotCredentialError, match="provider mismatch"):
        vault.load_bot_token(wrong_provider)

    await vault.clear_bot_token(session, installation=inst)  # type: ignore[arg-type]
    assert inst.encrypted_bot_token is None and vault.metadata(inst).configured is False
    assert inst.bot_token_scopes_json == []
