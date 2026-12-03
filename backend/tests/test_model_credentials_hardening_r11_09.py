"""``/model-credentials`` hardening (1.1.0, R11-09 review): re-verify re-checks the stored base
URL, the per-organization limit answers ``429`` over HTTP, a refused ``PUT`` still uses up its
re-authentication token, and a failed owner alert never turns a stored change into a ``500``.
"""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from mfa_support import (
    bearer,
    mfa_client,  # noqa: F401  (pytest fixture re-export)
)
from sqlalchemy.ext.asyncio import AsyncSession
from test_model_credentials_api_r11_09 import (  # noqa: F401  (fixture re-exports)
    KEY_A,
    URL,
    Verifier,
    _code,
    _enabled,
    _member,
    _put,
    _reauth,
    _rows,
    emails,
    verifier,
)

from app.application.admin import model_credentials as workflow
from app.clients import redis_client as redis_module
from app.core import egress_guard
from app.core.config import RateLimitRedisFailureMode, settings
from app.domains.model_provider.services.credential_verifier import VerificationResult
from app.models.provider_credential import OrgProviderCredential, OrgProviderCredentialEvent
from app.models.usage import AuditLog
from app.rate_limit import org_action, sliding_window

pytestmark = [pytest.mark.asyncio, pytest.mark.isolation]

GATEWAY = "https://gateway.example.com/v1"


async def _public(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


async def _private(host: str, port: int) -> list[str]:
    return ["10.0.0.5"]


async def _stored_gateway_key(
    monkeypatch: pytest.MonkeyPatch, client: AsyncClient, db_session: AsyncSession
) -> Any:
    owner = await _member(db_session)
    monkeypatch.setattr(egress_guard, "_resolver", _public)
    body = {"api_key": KEY_A, "label": "gw", "base_url": GATEWAY}
    stored = await _put(client, owner, "openai", body)
    assert stored.status_code == 200, stored.text
    return owner


async def _assert_reverify_refused(
    client: AsyncClient, db_session: AsyncSession, owner: Any, fake: Verifier
) -> None:
    calls = len(fake.calls)
    response = await client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["verified"] is False and body["reason"] == "base_url_not_allowed"
    assert body["credential"]["status"] == "active"
    assert body["credential"]["last_error_code"] == "base_url_not_allowed"
    assert len(fake.calls) == calls  # the key never left the process
    assert KEY_A not in response.text
    events = await _rows(db_session, OrgProviderCredentialEvent, owner.org_id)
    failed = [e for e in events if e.event_type == "verification_failed"]
    assert failed[-1].error_code == "base_url_not_allowed"
    audit = await _rows(db_session, AuditLog, owner.org_id)
    refused = [r for r in audit if r.action == "model_credential.verification_failed"]
    assert refused[-1].metadata_json["reason"] == "base_url_not_allowed"


# --- re-verify re-checks the stored base URL -----------------------------------------------


async def test_reverify_refuses_a_host_removed_from_the_allowlist(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,  # noqa: F811
) -> None:
    owner = await _stored_gateway_key(monkeypatch, mfa_client, db_session)
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", "other.example.com")
    await _assert_reverify_refused(mfa_client, db_session, owner, verifier)


async def test_reverify_refuses_a_host_now_resolving_to_a_private_address(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,  # noqa: F811
) -> None:
    owner = await _stored_gateway_key(monkeypatch, mfa_client, db_session)
    monkeypatch.setattr(egress_guard, "_resolver", _private)
    await _assert_reverify_refused(mfa_client, db_session, owner, verifier)

    monkeypatch.setattr(egress_guard, "_resolver", _public)
    again = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
    assert again.json()["verified"] is True
    assert verifier.calls[-1] == ("openai", KEY_A, GATEWAY)


# --- per-organization rate limit over HTTP ------------------------------------------------


class _Allowed:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.retry_after_seconds = 30


async def test_put_and_verify_share_the_organization_limit_over_http(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,  # noqa: F811
) -> None:
    owner = await _member(db_session)
    stored = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "x"})
    assert stored.status_code == 200
    headers = await _reauth(mfa_client, owner)  # issued before the limiter turns on
    counts: dict[str, int] = {}

    async def check(redis: Any, **kwargs: Any) -> _Allowed:
        key = str(kwargs.get("user_key"))
        counts[key] = counts.get(key, 0) + 1
        limit = int(kwargs.get("user_limit", 0))
        return _Allowed(not key.endswith(":model_credentials.write:org") or counts[key] <= limit)

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    monkeypatch.setattr(settings, "rate_limit_model_credential_requests", 1)
    monkeypatch.setattr(redis_module, "redis_client", object())
    monkeypatch.setattr(sliding_window, "check", check)

    first = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
    assert first.status_code == 200, first.text
    limited = await mfa_client.post(f"{URL}/openai/verify", headers=bearer(owner.access))
    assert limited.status_code == 429
    assert _code(limited) == "rate_limit_exceeded"
    assert limited.headers["X-RateLimit-Scope"] == "organization"
    assert limited.headers["Retry-After"] == "30"
    calls = len(verifier.calls)
    put = await mfa_client.put(
        f"{URL}/openai", headers=headers, json={"api_key": KEY_A, "label": "y"}
    )
    assert put.status_code == 429 and _code(put) == "rate_limit_exceeded"
    assert len(verifier.calls) == calls
    assert org_action.org_action_key("model_credentials.write", str(owner.org_id)) in counts

    # The limit ran before the re-authentication, so the token is still usable.
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    accepted = await mfa_client.put(
        f"{URL}/openai", headers=headers, json={"api_key": KEY_A, "label": "y"}
    )
    assert accepted.status_code == 200, accepted.text


# --- single-use re-authentication ---------------------------------------------------------


async def test_a_refused_put_still_uses_up_its_reauthentication_token(
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,  # noqa: F811
) -> None:
    owner = await _member(db_session)
    headers = await _reauth(mfa_client, owner)
    verifier.result = VerificationResult(ok=False, reason="invalid_key")
    body = {"api_key": KEY_A, "label": "x"}
    failed = await mfa_client.put(f"{URL}/openai", headers=headers, json=body)
    assert failed.status_code == 422 and _code(failed) == "verification_failed"

    verifier.result = VerificationResult(ok=True)
    replay = await mfa_client.put(f"{URL}/openai", headers=headers, json=body)
    assert replay.status_code == 403 and _code(replay) == "reauth_required"
    assert await _rows(db_session, OrgProviderCredential, owner.org_id) == []


# --- owner alerts after the commit --------------------------------------------------------


async def test_a_failed_owner_alert_keeps_the_stored_change(
    monkeypatch: pytest.MonkeyPatch,
    mfa_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    verifier: Verifier,  # noqa: F811
    emails: list[dict[str, Any]],  # noqa: F811
) -> None:
    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("owner lookup failed")

    monkeypatch.setattr(workflow, "owner_recipients", broken)
    owner = await _member(db_session)
    stored = await _put(mfa_client, owner, "openai", {"api_key": KEY_A, "label": "x"})
    assert stored.status_code == 200 and stored.json()["outcome"] == "set"
    removed = await mfa_client.delete(f"{URL}/openai", headers=await _reauth(mfa_client, owner))
    assert removed.status_code == 204
    assert emails == []
    rows = await _rows(db_session, OrgProviderCredential, owner.org_id)
    assert [row.status for row in rows] == ["revoked"]
