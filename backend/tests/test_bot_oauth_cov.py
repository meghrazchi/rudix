from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.bots.repositories.bots import BotRepository
from app.domains.bots.services import oauth as mod
from app.domains.bots.services.credential_vault import BotCredentialVault
from app.domains.bots.services.oauth import BotOAuthError, BotSlackOAuthService
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.models.organization import Organization
from app.models.usage import AuditLog
from app.models.user import User

_REAL = httpx.AsyncClient


@pytest.fixture(autouse=True)
def _slack_config(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "bot_slack_client_id", " cid ")
    monkeypatch.setattr(settings, "bot_slack_client_secret", SecretStr(" csecret "))
    monkeypatch.setattr(settings, "bot_slack_oauth_scopes", "chat:write,commands chat:write")
    monkeypatch.setattr(settings, "bot_slack_oauth_redirect_uri", None)


def _service() -> BotSlackOAuthService:
    return BotSlackOAuthService(
        credential_vault=BotCredentialVault(cipher=CredentialCipher(secret="s", key_id="k")),
        repository=BotRepository(),
        timeout_seconds=2,
    )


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


async def _org_user(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="BO", slug=f"bo-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"bo-{uuid4()}", email=f"{uuid4().hex[:8]}@bo.test"
    )
    db.add(user)
    await db.flush()
    return org, user


def _token_response(team_id: str = "T1", **extra: Any) -> dict[str, Any]:
    return {
        "ok": True,
        "access_token": "xoxb-secret-token",
        "scope": "chat:write,commands",
        "team": {"id": team_id, "name": "Acme"},
        "enterprise": {"id": "E1", "name": "Acme Corp"},
        "bot_user_id": "UBOT",
        "app_id": "A1",
        **extra,
    }


# ------------------------------------------------------------------ state + helpers


def test_scope_helpers_and_configuration_guards(monkeypatch: pytest.MonkeyPatch) -> None:
    assert mod._split_scopes("") == [] and mod._split_scopes("a, b c") == ["a", "b", "c"]
    assert mod._normalize_scopes([" a ", "a", "", "b"]) == ["a", "b"]
    assert mod._configured_slack_scopes() == ["chat:write", "commands"]
    assert mod._require_slack_client_id() == "cid"
    assert mod._require_slack_client_secret() == "csecret"
    monkeypatch.setattr(settings, "bot_slack_client_id", "  ")
    with pytest.raises(BotOAuthError, match="client ID"):
        mod._require_slack_client_id()
    monkeypatch.setattr(settings, "bot_slack_client_secret", None)
    with pytest.raises(BotOAuthError, match="client secret"):
        mod._require_slack_client_secret()
    monkeypatch.setattr(settings, "bot_slack_client_secret", SecretStr("  "))
    with pytest.raises(BotOAuthError, match="client secret"):
        mod._require_slack_client_secret()


def test_default_redirect_uri_uses_override_or_api_base(monkeypatch: pytest.MonkeyPatch) -> None:
    assert mod._default_slack_redirect_uri().endswith("/bots/slack/oauth/callback")
    monkeypatch.setattr(settings, "bot_slack_oauth_redirect_uri", "https://custom.test/cb")
    assert mod._default_slack_redirect_uri().startswith("https://custom.test/cb")


def test_state_signing_roundtrip_tamper_and_expiry() -> None:
    far_future = 4_102_444_800
    state = mod._encode_state({"provider": "slack", "exp": far_future, "k": "v"})
    assert mod._decode_state(state)["k"] == "v"

    payload, signature = state.split(".")
    for bad in (
        "no-dot",
        f"{payload}.{signature[:-2]}xx",
        f"{mod._b64url_encode(b'{}')}.{signature}",
        f"{mod._b64url_encode(b'[]')}.{mod._sign(mod._b64url_encode(b'[]'))}",
        f"{mod._b64url_encode(b'not json')}.{mod._sign(mod._b64url_encode(b'not json'))}",
    ):
        with pytest.raises(BotOAuthError, match="Invalid Slack OAuth state"):
            mod._decode_state(bad)
    expired = mod._encode_state({"provider": "slack", "exp": 1})
    with pytest.raises(BotOAuthError, match="expired"):
        mod._decode_state(expired)
    no_exp = mod._encode_state({"provider": "slack"})
    with pytest.raises(BotOAuthError, match="expired"):
        mod._decode_state(no_exp)


def test_small_helpers() -> None:
    assert mod._as_dict({"a": 1}) == {"a": 1} and mod._as_dict("x") == {}
    assert mod._require_string({"k": " v "}, "k") == "v"
    for payload in ({}, {"k": ""}, {"k": 5}):
        with pytest.raises(BotOAuthError, match="missing required metadata"):
            mod._require_string(payload, "k")


# ------------------------------------------------------------------ begin_install


@pytest.mark.asyncio
async def test_begin_install_builds_signed_state_and_audits(db_session: AsyncSession) -> None:
    org, user = await _org_user(db_session)
    result = await _service().begin_install(
        db_session, organization_id=org.id, user_id=user.id, request_id="req-1"
    )
    parts = urlsplit(result.authorization_url)
    query = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://slack.com/oauth/v2/authorize"
    assert query["client_id"] == ["cid"] and query["scope"] == ["chat:write,commands"]
    assert query["state"] == [result.state] and query["redirect_uri"] == [result.redirect_uri]
    state = mod._decode_state(result.state)
    assert state["organization_id"] == str(org.id) and state["user_id"] == str(user.id)
    # The callback recomputes the redirect URI, so the signed state does not carry it.
    assert "redirect_uri" not in state
    assert result.expires_in_seconds == settings.connector_oauth_state_ttl_seconds
    actions = [r[0] for r in (await db_session.execute(select(AuditLog.action))).all()]
    assert "bots.slack.oauth.started" in actions

    custom = await _service().begin_install(
        db_session,
        organization_id=org.id,
        user_id=user.id,
        scopes=[" a ", "a"],
        redirect_uri=f" {result.redirect_uri} ",
    )
    assert custom.scopes == ["a"] and custom.redirect_uri == result.redirect_uri

    with pytest.raises(BotOAuthError, match="must be the configured callback URL"):
        await _service().begin_install(
            db_session,
            organization_id=org.id,
            user_id=user.id,
            redirect_uri="https://x.test/cb",
        )


# ------------------------------------------------------------------ complete_install


async def _start(db: AsyncSession, org: Organization, user: User) -> str:
    return (await _service().begin_install(db, organization_id=org.id, user_id=user.id)).state


@pytest.mark.asyncio
async def test_complete_install_creates_then_updates_installation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _org_user(db_session)
    seen = _transport(monkeypatch, lambda r: httpx.Response(200, json=_token_response()))
    service = _service()

    created = await service.complete_install(
        db_session, state=await _start(db_session, org, user), code=" the-code "
    )
    inst = created.installation
    assert inst.organization_id == org.id and inst.external_workspace_id == "T1"
    assert inst.external_tenant_id == "E1" and inst.display_name == "Acme"
    assert inst.status == "enabled" and inst.config_json["oauth"]["bot_user_id"] == "UBOT"
    token = BotCredentialVault(cipher=CredentialCipher(secret="s", key_id="k")).load_bot_token(inst)
    assert token is not None and token.bot_token == "xoxb-secret-token"
    assert token.scopes == ["chat:write", "commands"]
    form = parse_qs(seen[0].content.decode())
    assert form["code"] == ["the-code"] and form["client_secret"] == ["csecret"]
    assert form["redirect_uri"] == [mod._default_slack_redirect_uri()]
    assert "xoxb-secret-token" not in str(inst.config_json)

    inst.status = "disabled"
    updated = await service.complete_install(
        db_session, state=await _start(db_session, org, user), code="c2"
    )
    assert updated.installation.id == inst.id and updated.installation.status == "enabled"
    actions = [r[0] for r in (await db_session.execute(select(AuditLog.action))).all()]
    assert "bots.installation.created" in actions and "bots.installation.updated" in actions


@pytest.mark.asyncio
async def test_complete_install_rejects_other_org_workspace_and_falls_back_to_requested_scopes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_a, user_a = await _org_user(db_session)
    org_b, user_b = await _org_user(db_session)
    _transport(monkeypatch, lambda r: httpx.Response(200, json=_token_response(scope="")))
    first = await _service().complete_install(
        db_session, state=await _start(db_session, org_a, user_a), code="c"
    )
    token = BotCredentialVault(cipher=CredentialCipher(secret="s", key_id="k")).load_bot_token(
        first.installation
    )
    assert token is not None and token.scopes == ["chat:write", "commands"]  # requested scopes

    with pytest.raises(BotOAuthError, match="already connected to another organization"):
        await _service().complete_install(
            db_session, state=await _start(db_session, org_b, user_b), code="c"
        )


@pytest.mark.asyncio
async def test_complete_install_validation_failures(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _org_user(db_session)
    service = _service()
    state = await _start(db_session, org, user)
    calls = _transport(monkeypatch, lambda r: httpx.Response(200, json=_token_response()))

    with pytest.raises(BotOAuthError, match="Invalid Slack OAuth state"):
        await service.complete_install(db_session, state="garbage", code="c")
    with pytest.raises(BotOAuthError, match="cancelled or rejected"):
        await service.complete_install(db_session, state=state, code=None, error="access_denied")
    for code in (None, "   "):
        with pytest.raises(BotOAuthError, match="code is required"):
            await service.complete_install(db_session, state=state, code=code)

    other_provider = mod._encode_state({"provider": "teams", "exp": 4_102_444_800})
    with pytest.raises(BotOAuthError, match="Invalid Slack OAuth state"):
        await service.complete_install(db_session, state=other_provider, code="c")
    for payload in (
        {"provider": "slack", "exp": 4_102_444_800, "user_id": str(uuid4())},
        {
            "provider": "slack",
            "exp": 4_102_444_800,
            "organization_id": "not-a-uuid",
            "user_id": str(uuid4()),
        },
    ):
        with pytest.raises(BotOAuthError, match="Invalid Slack OAuth state"):
            await service.complete_install(db_session, state=mod._encode_state(payload), code="c")
    assert calls == []  # no token exchange was attempted for any invalid state


@pytest.mark.asyncio
async def test_callback_uses_the_configured_redirect_uri_for_older_states(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # States issued before 1.0.x carried a redirect_uri; the callback no longer reads it.
    org, user = await _org_user(db_session)
    seen = _transport(monkeypatch, lambda r: httpx.Response(200, json=_token_response()))
    state = mod._encode_state(
        {
            "provider": "slack",
            "exp": 4_102_444_800,
            "organization_id": str(org.id),
            "user_id": str(user.id),
            "redirect_uri": "https://elsewhere.test/cb",
        }
    )
    await _service().complete_install(db_session, state=state, code="c")
    form = parse_qs(seen[0].content.decode())
    assert form["redirect_uri"] == [mod._default_slack_redirect_uri()]


@pytest.mark.asyncio
async def test_token_exchange_failures_are_safe(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _org_user(db_session)
    service = _service()

    async def attempt() -> None:
        await service.complete_install(
            db_session, state=await _start(db_session, org, user), code="c"
        )

    _transport(monkeypatch, lambda r: httpx.Response(500, text="secret detail"))
    with pytest.raises(BotOAuthError, match=r"HTTP 500") as exc:
        await attempt()
    assert "secret detail" not in str(exc.value)

    def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    _transport(monkeypatch, unreachable)
    with pytest.raises(BotOAuthError, match="unreachable"):
        await attempt()

    _transport(monkeypatch, lambda r: httpx.Response(200, json=["x"]))
    with pytest.raises(BotOAuthError, match="invalid payload"):
        await attempt()
    _transport(monkeypatch, lambda r: httpx.Response(200, json={"ok": False, "error": "bad_code"}))
    with pytest.raises(BotOAuthError, match="rejected") as rejected:
        await attempt()
    assert "bad_code" not in str(rejected.value)
    _transport(
        monkeypatch,
        lambda r: httpx.Response(200, json={"ok": True, "access_token": "t", "team": {}}),
    )
    with pytest.raises(BotOAuthError, match="missing required metadata"):
        await attempt()
