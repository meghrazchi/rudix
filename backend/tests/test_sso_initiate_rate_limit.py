"""SSO initiate rate limits (1.0.0, B1).

``GET /auth/sso/{organization_id}/initiate`` stores a ``saml_request`` one-time token per call.
It is limited per client IP (before the configuration lookup) and per organisation (before the
token is written): a refused call answers 429 with the standard envelope and writes nothing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.factory import get_auth_provider
from app.clients import redis_client as redis_module
from app.core.config import AuthProvider, Environment, settings
from app.core.metrics import registry
from app.core.settings.enums import RateLimitRedisFailureMode
from app.db.session import get_db_session
from app.db.tenant_context import bind_session_tenant
from app.domains.auth.services import one_time_tokens
from app.main import app
from app.models.auth_one_time_token import AuthOneTimeToken
from app.models.organization import Organization
from tests.redis_fakes import FakeRedis
from tests.saml_support import seed_sso_config

API = "/api/v1"


@pytest_asyncio.fixture
async def client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> AsyncIterator[AsyncClient]:
    for name, value in {
        "auth_provider": AuthProvider.app,
        "app_auth_secret": SecretStr("test-secret-sso-initiate"),
        "metrics_enabled": True,
        "rate_limit_enabled": True,
        "environment": Environment.test,
        "rate_limit_disable_in_test": False,
        "rate_limit_redis_failure_mode": RateLimitRedisFailureMode.open,
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(redis_module, "redis_client", FakeRedis())
    get_auth_provider.cache_clear()

    async def _override() -> AsyncIterator[AsyncSession]:
        db_session.info.pop("enforce_tenant_guard", None)
        bind_session_tenant(db_session, None)
        yield db_session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()
    get_auth_provider.cache_clear()


async def _org_with_sso(db_session: AsyncSession) -> Organization:
    org = Organization(name=f"SSO {uuid4().hex[:6]}", slug=f"sso-rl-{uuid4().hex[:8]}")
    db_session.add(org)
    await db_session.commit()
    await seed_sso_config(db_session, org.id)
    return org


async def _saml_requests(db_session: AsyncSession) -> int:
    result = await db_session.execute(
        select(func.count())
        .select_from(AuthOneTimeToken)
        .where(AuthOneTimeToken.purpose == "saml_request")
    )
    return int(result.scalar_one())


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _metric(reason: str) -> float:
    value = registry.get_sample_value(
        "rudix_auth_sso_events_total", {"result": "rate_limited", "reason": reason}
    )
    return float(value or 0.0)


async def _initiate(client: AsyncClient, org_id: object, ip: str = "203.0.113.5") -> int:
    response = await client.get(
        f"{API}/auth/sso/{org_id}/initiate",
        headers={"X-Forwarded-For": ip},
        follow_redirects=False,
    )
    return response.status_code


async def test_per_ip_limit_answers_429_without_a_new_token(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_initiate_rate_limit_per_ip_per_minute", 2)
    org = await _org_with_sso(db_session)
    before = _metric("initiate_ip_limit")

    assert [await _initiate(client, org.id) for _ in range(2)] == [302, 302]
    assert await _saml_requests(db_session) == 2

    response = await client.get(
        f"{API}/auth/sso/{org.id}/initiate",
        headers={"X-Forwarded-For": "203.0.113.5"},
        follow_redirects=False,
    )
    assert response.status_code == 429
    body = response.json()
    assert body["error"]["code"] == "rate_limit_exceeded"
    assert int(response.headers["Retry-After"]) > 0
    assert await _saml_requests(db_session) == 2
    assert _metric("initiate_ip_limit") == before + 1

    # Another client IP is not affected by the first one's limit.
    assert await _initiate(client, org.id, ip="203.0.113.6") == 302


async def test_per_org_limit_answers_429_without_a_new_token(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_initiate_rate_limit_per_org_per_minute", 2)
    org = await _org_with_sso(db_session)
    other = await _org_with_sso(db_session)
    before = _metric("initiate_org_limit")

    statuses = [await _initiate(client, org.id, ip=f"198.51.100.{n}") for n in range(3)]
    assert statuses == [302, 302, 429]
    assert await _saml_requests(db_session) == 2
    assert _metric("initiate_org_limit") == before + 1
    # The organisation limit is per organisation.
    assert await _initiate(client, other.id, ip="198.51.100.50") == 302


async def test_unknown_org_is_404_without_writes(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    assert await _initiate(client, uuid4()) == 404
    assert await _initiate(client, "not-a-uuid") == 404
    assert await _saml_requests(db_session) == 0


async def test_ip_limit_applies_before_the_lookup_of_an_unknown_org(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "sso_initiate_rate_limit_per_ip_per_minute", 1)
    assert await _initiate(client, uuid4(), ip="192.0.2.9") == 404
    assert await _initiate(client, uuid4(), ip="192.0.2.9") == 429
    assert await _saml_requests(db_session) == 0


async def test_saml_request_tokens_expire_and_are_purged(
    client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await _org_with_sso(db_session)
    assert await _initiate(client, org.id) == 302
    row = (
        await db_session.execute(
            select(AuthOneTimeToken).where(AuthOneTimeToken.purpose == "saml_request")
        )
    ).scalar_one()
    ttl = row.expires_at - row.created_at
    assert ttl == timedelta(seconds=settings.sso_saml_request_ttl_seconds)

    expires_at = _aware(row.expires_at)
    assert expires_at > datetime.now(UTC)
    # Nothing is purged while the request is still valid.
    assert await one_time_tokens.purge_expired(db_session, datetime.now(UTC)) == 0
    purged = await one_time_tokens.purge_expired(db_session, expires_at + timedelta(seconds=1))
    await db_session.commit()
    assert purged == 1
    assert await _saml_requests(db_session) == 0


def test_settings_defaults() -> None:
    from app.core.settings.account_security import AccountSecuritySettings

    defaults = AccountSecuritySettings()
    assert defaults.sso_initiate_rate_limit_per_ip_per_minute == 20
    assert defaults.sso_initiate_rate_limit_per_org_per_minute == 300
