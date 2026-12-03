"""R11-09 services: verifier probes and reason codes, base URL policy, per-organization rate
limit, credential service edge cases, runtime base URL use, and the F152 reset guard."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.admin import model_credentials as workflow
from app.clients import redis_client as redis_module
from app.core import egress_guard
from app.core.config import RateLimitRedisFailureMode, Settings, settings
from app.domains.ai.providers.context import CredentialSource, ProviderContext
from app.domains.ai.providers.credential_resolver import CredentialResolver, ResolvedCredential
from app.domains.ai.providers.errors import (
    ProviderAuthenticationError,
    ProviderInternalError,
    ProviderNotConfiguredError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.domains.ai.providers.factory import ProviderFactory, build_org_clients
from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.domains.model_provider.schemas.credentials import ModelCredentialSetRequest
from app.domains.model_provider.services import (
    base_url_policy,
    credential_service,
    credential_verifier,
    model_provider_service,
)
from app.domains.model_provider.services.credential_service import CredentialRequestError
from app.domains.model_provider.services.credential_verifier import VerificationResult
from app.interfaces.http import model_credentials as router_module
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.organization import Organization
from app.rate_limit import org_action, sliding_window
from app.shared.crypto.credential_cipher import CredentialCipher

# asyncio_mode = "auto": no module-level asyncio mark (it warns on the sync tests).

KEY = "sk-proj-" + "Service1" * 5
HOST = "gateway.example.com"


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings,
        "model_credential_encryption_keys",
        SecretStr(f"k1:{Fernet.generate_key().decode()}"),
    )
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", HOST)
    monkeypatch.setattr(settings, "model_credential_verify_timeout_seconds", 1.0)


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="R1109", slug=f"r1109-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


def _body(**kwargs: Any) -> ModelCredentialSetRequest:
    return ModelCredentialSetRequest(api_key=SecretStr(KEY), label="main", **kwargs)


async def _ok(provider: str, api_key: str, base_url: str | None) -> VerificationResult:
    return VerificationResult(ok=True)


# --- verifier --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ProviderAuthenticationError("x"), "invalid_key"),
        (ProviderPolicyBlockedError("x"), "invalid_key"),
        (ProviderQuotaExceededError("x"), "insufficient_quota"),
        (ProviderTimeoutError("x"), "network"),
        (ProviderUnavailableError("x"), "network"),
        (TimeoutError(), "network"),
        (ProviderInternalError("x"), "provider_error"),
    ],
)
def test_reason_for_maps_provider_errors(error: Exception, reason: str) -> None:
    assert credential_verifier.reason_for(error) == reason


async def test_verify_key_success_failure_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, str | None, float]] = []

    async def ok(api_key: str, base_url: str | None, timeout: float) -> None:
        seen.append((api_key, base_url, timeout))

    async def provider_error(api_key: str, base_url: str | None, timeout: float) -> None:
        raise ProviderQuotaExceededError(f"quota for {api_key}")

    async def sdk_error(api_key: str, base_url: str | None, timeout: float) -> None:
        raise RuntimeError(f"Incorrect API key provided: {api_key}")

    async def slow(api_key: str, base_url: str | None, timeout: float) -> None:
        await asyncio.sleep(5)

    def translate(exc: Exception) -> Exception:
        return ProviderAuthenticationError("translated")

    probes = credential_verifier.PROBES
    monkeypatch.setitem(probes, "openai", (ok, translate))
    assert await credential_verifier.verify_key("openai", KEY, None) == VerificationResult(True)
    assert seen == [(KEY, None, 1.0)]

    monkeypatch.setitem(probes, "openai", (provider_error, translate))
    assert (await credential_verifier.verify_key("openai", KEY, None)).reason == (
        "insufficient_quota"
    )
    monkeypatch.setitem(probes, "openai", (sdk_error, translate))
    assert (await credential_verifier.verify_key("openai", KEY, None)).reason == "invalid_key"

    monkeypatch.setattr(settings, "model_credential_verify_timeout_seconds", 0.01)
    monkeypatch.setitem(probes, "openai", (slow, translate))
    result = await credential_verifier.verify_key("openai", KEY, None)
    assert result == VerificationResult(ok=False, reason="network")


class _Closable:
    def __init__(self, calls: list[Any], **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.calls = calls
        self.models = SimpleNamespace(list=self._list)

    async def _list(self, **kwargs: Any) -> None:
        self.calls.append(("list", self.kwargs, kwargs))

    async def close(self) -> None:
        self.calls.append(("close",))


async def test_openai_and_anthropic_probes_list_one_page_and_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import anthropic
    import openai

    calls: list[Any] = []
    monkeypatch.setattr(openai, "AsyncOpenAI", lambda **kw: _Closable(calls, **kw))
    monkeypatch.setattr(anthropic, "AsyncAnthropic", lambda **kw: _Closable(calls, **kw))
    await credential_verifier._probe_openai(KEY, "https://h/v1", 2.0)
    await credential_verifier._probe_anthropic(KEY, None, 2.0)
    assert calls[0][1]["base_url"] == "https://h/v1" and calls[0][1]["max_retries"] == 0
    assert calls[1] == ("close",)
    assert calls[2][2] == {"limit": 1} and calls[3] == ("close",)


async def test_gemini_probe_lists_one_page_and_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    from google import genai

    calls: list[Any] = []

    class _Aio:
        def __init__(self) -> None:
            self.models = SimpleNamespace(list=self._list)

        async def _list(self, **kwargs: Any) -> None:
            calls.append(kwargs)

        async def aclose(self) -> None:
            calls.append("closed")

    class _Client:
        def __init__(self, **kwargs: Any) -> None:
            calls.append(kwargs["http_options"].base_url)
            self.aio = _Aio()

    monkeypatch.setattr(genai, "Client", _Client)
    await credential_verifier._probe_gemini(KEY, None, 2.0)
    await credential_verifier._probe_gemini(KEY, "https://h/", 2.0)
    assert calls[0] == str(settings.gemini_base_url)
    assert calls[1] == {"config": {"page_size": 1}} and calls[2] == "closed"
    assert calls[3] == "https://h/"


def test_translators_use_each_provider_mapping() -> None:
    error = RuntimeError("boom")
    assert isinstance(credential_verifier._translate_openai(error), ProviderInternalError)
    assert isinstance(credential_verifier._translate_anthropic(error), ProviderInternalError)
    assert isinstance(credential_verifier._translate_gemini(error), ProviderInternalError)


# --- base URL policy -----------------------------------------------------------------------


def test_base_url_syntax_and_allowlist() -> None:
    assert base_url_policy.check_base_url_syntax(f"https://{HOST}/v1/") == f"https://{HOST}/v1"
    assert base_url_policy.base_url_allowed(f"https://{HOST.upper()}./v1")
    for url in (f"http://{HOST}", "https://other.example.com", "https://10.0.0.1", "nope"):
        assert not base_url_policy.base_url_allowed(url)


async def test_base_url_resolution_failure_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(host: str, port: int) -> list[str]:
        raise OSError("no such host")

    monkeypatch.setattr(egress_guard, "_resolver", broken)
    with pytest.raises(base_url_policy.BaseUrlNotAllowedError):
        await base_url_policy.check_base_url(f"https://{HOST}/v1")


def test_allowed_hosts_setting_takes_host_names_only() -> None:
    from app.core.settings.model_credentials import ModelCredentialsSettings, allowed_host_set

    assert allowed_host_set(" A.example.com., ,b.example.com") == {
        "a.example.com",
        "b.example.com",
    }
    assert ModelCredentialsSettings(model_provider_allowed_hosts="a.example.com")
    with pytest.raises(ValidationError):
        ModelCredentialsSettings(model_provider_allowed_hosts="https://a.example.com/v1")
    assert "model_provider_allowed_hosts" in Settings.model_fields


# --- per-organization rate limit -------------------------------------------------------------


class _Result:
    def __init__(self, allowed: bool) -> None:
        self.allowed = allowed
        self.retry_after_seconds = 7


async def test_org_action_limit_allows_then_refuses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(redis_module, "redis_client", object())
    keys: list[str] = []
    budget = iter([True, False])

    async def check(redis: Any, *, user_key: str, user_limit: int, window_seconds: int) -> Any:
        keys.append(user_key)
        return _Result(next(budget))

    monkeypatch.setattr(sliding_window, "check", check)
    org = str(uuid4())
    await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    with pytest.raises(HTTPException) as caught:
        await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    assert caught.value.status_code == 429
    assert caught.value.headers == {"Retry-After": "7", "X-RateLimit-Scope": "organization"}
    assert keys == [org_action.org_action_key("a", org)] * 2
    assert f"{{org:{org}}}" in keys[0]


async def test_org_action_limit_failure_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    org = str(uuid4())
    await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(redis_module, "redis_client", None)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.closed)
    with pytest.raises(HTTPException) as no_redis:
        await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    assert no_redis.value.status_code == 503

    async def broken(*args: Any, **kwargs: Any) -> Any:
        raise ConnectionError("down")

    monkeypatch.setattr(redis_module, "redis_client", object())
    monkeypatch.setattr(sliding_window, "check", broken)
    with pytest.raises(HTTPException) as closed:
        await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)
    assert closed.value.status_code == 503
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    await org_action.enforce_org_action_limit(action="a", organization_id=org, limit=1)


async def test_router_key_change_limit_uses_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    async def record(**kwargs: Any) -> None:
        seen.append(kwargs)

    monkeypatch.setattr(router_module, "enforce_org_action_limit", record)
    monkeypatch.setattr(settings, "rate_limit_model_credential_requests", 3)
    org = uuid4()
    principal = SimpleNamespace(organization_id=str(org), user_id="not-a-uuid")
    await router_module._key_change_limit(principal)  # type: ignore[arg-type]
    assert seen == [{"action": "model_credentials.write", "organization_id": str(org), "limit": 3}]
    assert router_module._user_id(principal) is None  # type: ignore[arg-type]
    with pytest.raises(HTTPException) as caught:
        router_module._org_id(SimpleNamespace(organization_id="bad"))  # type: ignore[arg-type]
    assert caught.value.status_code == 403
    request = SimpleNamespace(state=SimpleNamespace(request_id=None))
    assert router_module._request_id(request) is None  # type: ignore[arg-type]


# --- credential service edges --------------------------------------------------------------


async def test_same_key_check_tolerates_a_retired_encryption_key(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    first = await credential_service.set_credential(
        db_session,
        organization_id=org.id,
        provider="openai",
        body=_body(),
        actor_user_id=None,
        verifier=_ok,
    )
    first.row.encryption_key_id = "retired"
    again = await credential_service.set_credential(
        db_session,
        organization_id=org.id,
        provider="openai",
        body=_body(),
        actor_user_id=None,
        verifier=_ok,
    )
    assert again.outcome == "rotated"


async def test_verify_with_an_undecryptable_key_reports_credential_unavailable(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    await credential_service.set_credential(
        db_session,
        organization_id=org.id,
        provider="openai",
        body=_body(),
        actor_user_id=None,
        verifier=_ok,
    )
    monkeypatch.setattr(
        settings,
        "model_credential_encryption_keys",
        SecretStr(f"k9:{Fernet.generate_key().decode()}"),
    )
    called: list[str] = []

    async def never(provider: str, api_key: str, base_url: str | None) -> VerificationResult:
        called.append(provider)
        return VerificationResult(ok=True)

    outcome = await credential_service.verify_stored(
        db_session, organization_id=org.id, provider="openai", actor_user_id=None, verifier=never
    )
    assert outcome.result.reason == "credential_unavailable"
    assert (
        outcome.row.status == "active" and outcome.row.last_error_code == "credential_unavailable"
    )
    assert called == []


async def test_verification_failure_without_a_reason_is_a_provider_error(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    await credential_service.set_credential(
        db_session,
        organization_id=org.id,
        provider="openai",
        body=_body(),
        actor_user_id=None,
        verifier=_ok,
    )

    async def failed(provider: str, api_key: str, base_url: str | None) -> VerificationResult:
        return VerificationResult(ok=False)

    outcome = await credential_service.verify_stored(
        db_session, organization_id=org.id, provider="openai", actor_user_id=None, verifier=failed
    )
    assert outcome.row.last_error_code == "provider_error" and not outcome.marked_invalid


async def test_concurrent_set_is_a_conflict(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def clash(*args: Any, **kwargs: Any) -> Any:
        raise IntegrityError("insert", {}, Exception("unique"))

    async def enabled(session: Any, organization_id: Any) -> None:
        return None

    monkeypatch.setattr(credential_service, "set_credential", clash)
    monkeypatch.setattr(workflow, "require_enabled", enabled)
    with pytest.raises(CredentialRequestError) as caught:
        await workflow.set_key(
            db_session,
            organization_id=uuid4(),
            provider="openai",
            body=_body(),
            actor_user_id=None,
        )
    assert caught.value.code == "conflict" and caught.value.status_code == 409


def test_request_model_cleans_label_and_blank_base_url() -> None:
    body = ModelCredentialSetRequest(api_key=SecretStr(f"  {KEY} "), label=" main ", base_url="  ")
    assert body.api_key.get_secret_value() == KEY
    assert body.label == "main" and body.base_url is None
    assert KEY not in repr(body)
    explicit = ModelCredentialSetRequest.model_validate(
        {"api_key": KEY, "label": "x", "base_url": None}
    )
    assert explicit.base_url is None


# --- runtime use of base URLs -------------------------------------------------------------


class _SessionFactory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> _SessionFactory:
        return self

    async def __aenter__(self) -> AsyncSession:
        return self.session

    async def __aexit__(self, *exc: object) -> None:
        return None


async def _stored_with_base_url(db: AsyncSession, base_url: str) -> Any:
    org = await _org(db)
    payload = CredentialCipher.for_model_credentials().encrypt(KEY)
    row = await ProviderCredentialRepository().create(
        db,
        organization_id=org.id,
        provider="openai",
        label="main",
        encrypted_secret=payload.ciphertext,
        encryption_key_id=payload.key_id,
        encryption_algorithm=payload.algorithm,
        secret_fingerprint=payload.fingerprint,
        secret_last4=KEY[-4:],
        base_url=base_url,
        actor_user_id=None,
    )
    return org, row


async def test_load_secret_carries_an_allowlisted_base_url(db_session: AsyncSession) -> None:
    org, row = await _stored_with_base_url(db_session, f"https://{HOST}/v1")
    resolver = CredentialResolver(session_factory=_SessionFactory(db_session))
    credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=1
    )
    loaded = await resolver.load_secret(ProviderContext(org.id), credential)
    assert loaded.base_url == f"https://{HOST}/v1"


async def test_load_secret_refuses_a_host_removed_from_the_allowlist(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, row = await _stored_with_base_url(db_session, f"https://{HOST}/v1")
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", "")
    resolver = CredentialResolver(session_factory=_SessionFactory(db_session))
    credential = ResolvedCredential(
        provider="openai", source=CredentialSource.organization, credential_id=row.id, version=1
    )
    with pytest.raises(ProviderNotConfiguredError) as caught:
        await resolver.load_secret(ProviderContext(org.id), credential)
    assert caught.value.reason == "base_url_not_allowed"


def test_build_org_clients_send_the_key_to_the_base_url() -> None:
    factory = ProviderFactory()
    url = f"https://{HOST}/v1"
    openai = build_org_clients(factory, "openai", "sk-org-openai", url)
    assert str(openai.chat._client.base_url).rstrip("/") == url  # type: ignore[attr-defined]
    assert str(openai.embedding._client.base_url).rstrip("/") == url  # type: ignore[union-attr]
    anthropic = build_org_clients(factory, "anthropic", "sk-ant-org", url)
    assert str(anthropic.chat._client.base_url).rstrip("/") == url  # type: ignore[attr-defined]
    gemini = build_org_clients(factory, "gemini", "AIza-org", url)
    options = gemini.chat._client._api_client._http_options  # type: ignore[attr-defined]
    assert options.base_url.rstrip("/") == url


# --- F152 reset keeps the owner's policy ------------------------------------------------------


async def test_admin_reset_keeps_own_keys_only(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    db_session.add(
        OrgModelProviderSettings(
            organization_id=org.id,
            llm_model="gpt-x",
            disabled_models=["a"],
            own_keys_only=True,
            version=1,
        )
    )
    await db_session.flush()
    await model_provider_service.delete_settings_with_log(
        db_session, organization_id=org.id, deleted_by_id=None, change_note=None
    )
    row = (
        await db_session.execute(
            select(OrgModelProviderSettings).where(
                OrgModelProviderSettings.organization_id == org.id
            )
        )
    ).scalar_one()
    assert row.own_keys_only is True and row.llm_model is None and row.disabled_models == []
