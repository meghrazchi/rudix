"""Egress guard for admin- and user-controlled URLs (1.0.0, C1, R10-04).

Webhook receivers and the Teams ``serviceUrl`` are resolved, checked against every
non-public address form, and pinned before a request leaves. Names are never resolved for
real: the guard's resolver is replaced in each test.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, ClassVar
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.auth.token_codec import create_app_access_token
from app.core import egress_guard
from app.core.config import AuthProvider, settings
from app.core.egress_guard import (
    CheckedTarget,
    EgressBlockedError,
    check_url_syntax,
    guarded_post,
    is_public_address,
    resolve_checked_target,
)
from app.core.metrics import registry
from app.db.session import get_db_session
from app.domains.bots.schemas.bots import BotAskResponse
from app.domains.bots.services.adapters import BotAskEvent
from app.domains.bots.services.delivery import BotDeliveryService
from app.domains.webhooks.schemas.webhooks import _is_ssrf_risk
from app.main import app
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.models.webhook import Webhook

_NON_PUBLIC = [
    "127.0.0.1",
    "127.10.0.1",
    "10.0.0.1",
    "172.16.0.1",
    "172.31.255.254",
    "192.168.1.1",
    "169.254.169.254",
    "100.64.0.1",
    "0.0.0.0",
    "224.0.0.1",
    "240.0.0.1",
    "255.255.255.255",
    "192.0.2.10",
    "198.18.0.1",
    "::1",
    "::",
    "fe80::1",
    "fe80::1%eth0",
    "fc00::1",
    "fd00:ec2::254",
    "ff02::1",
    "::ffff:127.0.0.1",
    "::ffff:169.254.169.254",
    "64:ff9b::a9fe:a9fe",
    "64:ff9b::7f00:1",
    "2002:a9fe:a9fe::1",
    "2001:db8::1",
    "not-an-address",
]
_PUBLIC = ["93.184.215.14", "8.8.8.8", "2606:2800:21f:cb07:6820:80da:af6b:8b2c"]


def _blocked(target: str, reason: str) -> float:
    value = registry.get_sample_value(
        "rudix_egress_guard_blocked_total", {"target": target, "reason": reason}
    )
    return float(value or 0.0)


def _resolver(addresses: dict[str, list[str]]) -> Any:
    calls: list[tuple[str, int]] = []

    async def _resolve(host: str, port: int) -> list[str]:
        calls.append((host, port))
        if host not in addresses:
            raise OSError("name not known")
        return addresses[host]

    _resolve.calls = calls  # type: ignore[attr-defined]
    return _resolve


class _RecordingClient:
    instances: ClassVar[list[_RecordingClient]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.posts: list[dict[str, Any]] = []
        _RecordingClient.instances.append(self)

    async def __aenter__(self) -> _RecordingClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def post(self, url: str, **kwargs: Any) -> httpx.Response:
        self.posts.append({"url": url, **kwargs})
        return httpx.Response(204, request=httpx.Request("POST", url))


@pytest.fixture
def recording_client(monkeypatch: pytest.MonkeyPatch) -> type[_RecordingClient]:
    _RecordingClient.instances = []
    monkeypatch.setattr(egress_guard.httpx, "AsyncClient", _RecordingClient)
    return _RecordingClient


# --- address classification -------------------------------------------------------------


@pytest.mark.parametrize("address", _NON_PUBLIC)
def test_non_public_addresses_are_refused(address: str) -> None:
    assert is_public_address(address) is False


@pytest.mark.parametrize("address", _PUBLIC)
def test_public_addresses_are_allowed(address: str) -> None:
    assert is_public_address(address) is True


# --- syntax checks (create and update) --------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "ftp://example.com/hook",
        "file:///etc/passwd",
        "gopher://example.com/",
        "https://user:pass@example.com/hook",
        "https://example.com:22/hook",
        "https://example.com:25/hook",
        "http://localhost/hook",
        "http://localhost./hook",
        "http://metadata.localhost/hook",
        "http://[::1]/hook",
        "http://[::ffff:169.254.169.254]/latest/meta-data",
        "http://[fd00:ec2::254]/",
        "http://169.254.169.254/latest/meta-data",
        "http://100.100.100.200/",
        "http://0.0.0.0:8080/",
        "https://",
        "https://example.com:99999/",
    ],
)
def test_webhook_urls_that_fail_the_syntax_check(url: str) -> None:
    assert _is_ssrf_risk(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/hook",
        "http://example.com/hook",
        "https://example.com:8443/hook?x=1",
        "https://93.184.215.14/hook",
    ],
)
def test_webhook_urls_that_pass_the_syntax_check(url: str) -> None:
    assert _is_ssrf_risk(url) is False


def test_https_only_targets_refuse_http() -> None:
    with pytest.raises(EgressBlockedError) as exc:
        check_url_syntax("http://example.com/", target="teams_reply", require_https=True)
    assert exc.value.reason == "scheme"


# --- resolution and pinning -------------------------------------------------------------


async def test_a_name_that_resolves_to_a_private_address_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        egress_guard, "_resolver", _resolver({"rebind.example": ["93.184.215.14", "10.0.0.5"]})
    )
    before = _blocked("webhook", "address")
    with pytest.raises(EgressBlockedError) as exc:
        await resolve_checked_target("https://rebind.example/hook", target="webhook")
    assert exc.value.reason == "address"
    assert _blocked("webhook", "address") == before + 1


async def test_a_numeric_host_name_is_resolved_and_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"2130706433": ["127.0.0.1"]}))
    assert _is_ssrf_risk("http://2130706433/") is False  # a name for the syntax check
    with pytest.raises(EgressBlockedError):
        await resolve_checked_target("http://2130706433/", target="webhook")


async def test_an_unresolvable_host_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({}))
    with pytest.raises(EgressBlockedError) as exc:
        await resolve_checked_target("https://missing.example/", target="webhook")
    assert exc.value.reason == "resolution"


async def test_an_empty_resolution_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"empty.example": []}))
    with pytest.raises(EgressBlockedError) as exc:
        await resolve_checked_target("https://empty.example/", target="webhook")
    assert exc.value.reason == "resolution"


async def test_checked_target_pins_the_address_and_keeps_the_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    resolve = _resolver({"hooks.example": ["2606:2800:21f:cb07:6820:80da:af6b:8b2c"]})
    monkeypatch.setattr(egress_guard, "_resolver", resolve)
    checked = await resolve_checked_target("https://Hooks.Example.:8443/in?a=1", target="webhook")
    assert checked == CheckedTarget(
        scheme="https",
        host="hooks.example",
        port=8443,
        address="2606:2800:21f:cb07:6820:80da:af6b:8b2c",
        path_and_query="/in?a=1",
    )
    assert checked.pinned_url == "https://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]:8443/in?a=1"
    assert checked.host_header == "hooks.example:8443"
    assert resolve.calls == [("hooks.example", 8443)]


def test_host_header_omits_default_port_and_brackets_ipv6() -> None:
    target = CheckedTarget(
        scheme="http", host="2606:2800::1", port=80, address="2606:2800::1", path_and_query="/"
    )
    assert target.host_header == "[2606:2800::1]"


async def test_guarded_post_connects_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, recording_client: type[_RecordingClient]
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"hooks.example": ["8.8.8.8"]}))
    response = await guarded_post(
        "https://hooks.example/in",
        target="webhook",
        timeout=5.0,
        headers={"X-Test": "1"},
        content=b"{}",
    )
    assert response.status_code == 204
    (client,) = recording_client.instances
    assert client.kwargs == {"timeout": 5.0, "follow_redirects": False, "trust_env": False}
    (post,) = client.posts
    assert post["url"] == "https://8.8.8.8:443/in"
    assert post["headers"] == {"X-Test": "1", "Host": "hooks.example"}
    assert post["content"] == b"{}"
    assert post["extensions"] == {"sni_hostname": "hooks.example"}


async def test_guarded_post_over_http_sends_json_without_sni(
    monkeypatch: pytest.MonkeyPatch, recording_client: type[_RecordingClient]
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"hooks.example": ["8.8.8.8"]}))
    await guarded_post("http://hooks.example/in", target="webhook", timeout=1.0, json={"a": 1})
    (post,) = recording_client.instances[0].posts
    assert post == {
        "url": "http://8.8.8.8:80/in",
        "headers": {"Host": "hooks.example"},
        "json": {"a": 1},
    }


async def test_guarded_post_never_connects_when_refused(
    monkeypatch: pytest.MonkeyPatch, recording_client: type[_RecordingClient]
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"meta.example": ["169.254.169.254"]}))
    with pytest.raises(EgressBlockedError):
        await guarded_post("http://meta.example/", target="webhook", timeout=1.0)
    assert recording_client.instances == []


async def test_system_resolver_returns_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _getaddrinfo(host: str, port: int, **_kwargs: Any) -> list[Any]:
        assert (host, port) == ("hooks.example", 443)
        return [(2, 1, 6, "", ("8.8.8.8", 443)), (10, 1, 6, "", ("2001:4860::8888", 443, 0, 0))]

    import asyncio

    loop = asyncio.get_running_loop()
    monkeypatch.setattr(loop, "getaddrinfo", _getaddrinfo)
    assert await egress_guard._system_resolver("hooks.example", 443) == [
        "8.8.8.8",
        "2001:4860::8888",
    ]


# --- webhook API ------------------------------------------------------------------------


@pytest_asyncio.fixture
async def admin_client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    monkeypatch.setattr(settings, "app_auth_secret", SecretStr("test-secret"))
    monkeypatch.setattr(settings, "app_auth_issuer", "rudix-test")
    monkeypatch.setattr(settings, "app_auth_audience", "rudix-test-audience")
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    get_auth_provider.cache_clear()

    async def _override_db() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = _override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _seed_admin(db_session: AsyncSession) -> tuple[Organization, dict[str, str]]:
    org = Organization(name=f"Org {uuid4().hex[:6]}", slug=f"org-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id,
        external_auth_id=f"user-{uuid4().hex[:8]}",
        email=f"user-{uuid4().hex[:8]}@example.com",
        display_name="Admin",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db_session.commit()
    token = create_app_access_token(
        user_id=str(user.id),
        organization_id=str(org.id),
        role=OrganizationRole.admin.value,
        email=user.email,
        secret="test-secret",
        issuer="rudix-test",
        audience="rudix-test-audience",
        expires_in_seconds=3600,
    )
    return org, {"Authorization": f"Bearer {token}", "X-Organization-ID": str(org.id)}


@pytest.mark.parametrize(
    "url",
    ["http://[::ffff:127.0.0.1]/hook", "http://169.254.169.254/", "https://example.com:22/"],
)
async def test_create_webhook_refuses_non_public_targets(
    admin_client: AsyncClient, db_session: AsyncSession, url: str
) -> None:
    _, headers = await _seed_admin(db_session)
    response = await admin_client.post(
        "/api/v1/admin/webhooks",
        json={"name": "Bad", "url": url, "event_types": []},
        headers=headers,
    )
    assert response.status_code == 422


async def test_webhook_test_delivery_to_a_name_with_a_private_address_is_blocked(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    recording_client: type[_RecordingClient],
) -> None:
    org, headers = await _seed_admin(db_session)
    webhook = Webhook(
        organization_id=org.id,
        name="Hook",
        url="https://internal-looking.example/hook",
        secret_prefix="whsec_testprefix",
        secret_hash="a" * 64,
        event_types=["document.indexed"],
        status="active",
        retry_policy={"max_attempts": 3, "backoff_seconds": 30},
    )
    db_session.add(webhook)
    await db_session.commit()
    monkeypatch.setattr(
        egress_guard,
        "_resolver",
        _resolver({"internal-looking.example": ["169.254.169.254"]}),
    )

    response = await admin_client.post(f"/api/v1/admin/webhooks/{webhook.id}/test", headers=headers)

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["status"] == "failed"
    assert item["http_status_code"] is None
    assert item["response_body"] is None
    assert item["error_message"] == "Delivery blocked: The URL must point to a public host."
    assert recording_client.instances == []


# --- Teams reply ------------------------------------------------------------------------


class _Token:
    bot_token = "teams-bearer-token"


class _Vault:
    def load_bot_token(self, _installation: object) -> _Token:
        return _Token()


def _teams_event(service_url: str) -> BotAskEvent:
    return BotAskEvent(
        provider="teams",
        external_workspace_id="TENANT",
        external_user_id="AAD",
        question="Q?",
        service_url=service_url,
        conversation_id="CONV",
        activity_id=None,
    )


@pytest.mark.parametrize(
    ("service_url", "addresses"),
    [
        ("http://smba.example/emea/", ["52.112.0.10"]),
        ("https://smba.example/emea/", ["10.1.2.3"]),
        ("https://user@smba.example/emea/", ["52.112.0.10"]),
    ],
)
async def test_teams_reply_to_a_non_public_service_url_is_not_sent(
    monkeypatch: pytest.MonkeyPatch,
    recording_client: type[_RecordingClient],
    service_url: str,
    addresses: list[str],
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"smba.example": addresses}))
    service = BotDeliveryService(credential_vault=_Vault())  # type: ignore[arg-type]
    result = await service.deliver_response(
        installation=object(),  # type: ignore[arg-type]
        event=_teams_event(service_url),
        response=BotAskResponse(ok=True, provider="teams", text="answer"),
    )
    assert result.delivered is False
    assert result.error_code == "delivery_target_blocked"
    assert recording_client.instances == []


async def test_teams_reply_to_a_public_service_url_is_pinned(
    monkeypatch: pytest.MonkeyPatch, recording_client: type[_RecordingClient]
) -> None:
    monkeypatch.setattr(egress_guard, "_resolver", _resolver({"smba.example": ["52.112.0.10"]}))
    service = BotDeliveryService(credential_vault=_Vault())  # type: ignore[arg-type]
    result = await service.deliver_response(
        installation=object(),  # type: ignore[arg-type]
        event=_teams_event("https://smba.example/emea/"),
        response=BotAskResponse(ok=True, provider="teams", text="answer"),
    )
    assert result.delivered is True
    (post,) = recording_client.instances[0].posts
    assert post["url"] == "https://52.112.0.10:443/emea/v3/conversations/CONV/activities"
    assert post["headers"]["Host"] == "smba.example"
    assert post["headers"]["Authorization"] == "Bearer teams-bearer-token"
