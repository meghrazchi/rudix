from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.errors import AuthenticationError, AuthorizationError
from app.auth.providers import jwt_jwks_provider as mod
from app.auth.providers.jwt_jwks_provider import JwtJwksAuthProvider
from app.core.config import AuthProvider, settings
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

ISSUER = "https://idp.example.com"
AUD = "rudix-api"


def _request(headers: dict[str, str]) -> Request:
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        }
    )


def _material(kid: str) -> tuple[Any, dict[str, Any]]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
    return key, jwk


def _token(key: Any, kid: str | None = "k1", **overrides: Any) -> str:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": "ext-1",
        "iss": ISSUER,
        "aud": AUD,
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    headers = {"kid": kid} if kid is not None else {}
    return jwt.encode(claims, key, algorithm="RS256", headers=headers)


@pytest.fixture
def clerk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_provider", AuthProvider.clerk)
    monkeypatch.setattr(settings, "clerk_jwks_url", "https://idp.example.com/jwks")
    monkeypatch.setattr(settings, "clerk_jwt_issuer", ISSUER + "/")
    monkeypatch.setattr(settings, "clerk_jwt_audience", AUD)
    monkeypatch.setattr(settings, "auth_jwks_cache_ttl_seconds", 300)


# ----------------------------------------------------------- static helpers


def test_extract_bearer_token_validation() -> None:
    extract = JwtJwksAuthProvider._extract_bearer_token
    assert extract(_request({"authorization": "Bearer  abc "})) == "abc"
    with pytest.raises(AuthenticationError, match="Missing"):
        extract(_request({}))
    with pytest.raises(AuthenticationError, match="Invalid authorization"):
        extract(_request({"authorization": "Basic abc"}))
    with pytest.raises(AuthenticationError, match="Invalid authorization"):
        extract(_request({"authorization": "Bearer "}))


def test_resolve_requested_org_and_selection() -> None:
    resolve = JwtJwksAuthProvider._resolve_requested_org
    assert resolve(_request({})) is None
    assert resolve(_request({"x-organization-id": " org-1 "})) == "org-1"
    with pytest.raises(AuthorizationError, match="invalid"):
        resolve(_request({"x-organization-id": "   "}))

    select = JwtJwksAuthProvider._select_active_organization
    roles = {"a": "admin", "b": "member"}
    assert select(requested_org="b", default_org="a", organization_roles=roles) == ("b", "member")
    assert select(requested_org=None, default_org="a", organization_roles=roles) == ("a", "admin")
    assert select(requested_org=None, default_org="zzz", organization_roles=roles) == (
        "a",
        "admin",
    )
    with pytest.raises(AuthorizationError, match="Cross-organization"):
        select(requested_org="other", default_org="a", organization_roles=roles)


def test_provider_config_for_each_provider(monkeypatch: pytest.MonkeyPatch, clerk: None) -> None:
    provider = JwtJwksAuthProvider()
    assert provider._provider_config() == ("clerk", "https://idp.example.com/jwks", ISSUER, AUD)

    for attr, msg in (
        ("clerk_jwks_url", "JWKS URL"),
        ("clerk_jwt_issuer", "issuer"),
        ("clerk_jwt_audience", "audience"),
    ):
        with monkeypatch.context() as m:
            m.setattr(settings, attr, None)
            with pytest.raises(AuthenticationError, match=msg):
                provider._provider_config()

    monkeypatch.setattr(settings, "auth_provider", AuthProvider.supabase)
    monkeypatch.setattr(settings, "supabase_jwks_url", "https://sb.example.com/jwks")
    monkeypatch.setattr(settings, "supabase_jwt_issuer", "https://sb.example.com/auth/")
    monkeypatch.setattr(settings, "supabase_jwt_audience", "authenticated")
    assert provider._provider_config() == (
        "supabase",
        "https://sb.example.com/jwks",
        "https://sb.example.com/auth",
        "authenticated",
    )
    for attr, msg in (
        ("supabase_jwks_url", "JWKS URL"),
        ("supabase_jwt_issuer", "issuer"),
        ("supabase_jwt_audience", "audience"),
    ):
        with monkeypatch.context() as m:
            m.setattr(settings, attr, None)
            with pytest.raises(AuthenticationError, match=msg):
                provider._provider_config()

    monkeypatch.setattr(settings, "auth_provider", AuthProvider.app)
    with pytest.raises(AuthenticationError, match="not supported"):
        provider._provider_config()


def test_parse_jwks_filters_bad_entries() -> None:
    parse = JwtJwksAuthProvider._parse_jwks
    keys = parse({"keys": ["junk", {"kid": ""}, {"kid": 3}, {"kid": " a ", "n": "1"}]})
    assert list(keys) == ["a"]
    with pytest.raises(AuthenticationError, match="invalid"):
        parse({"keys": "nope"})
    with pytest.raises(AuthenticationError, match="No signing keys"):
        parse({"keys": [{"no": "kid"}]})


@pytest.mark.asyncio
async def test_fetch_jwks_http(monkeypatch: pytest.MonkeyPatch) -> None:
    real = httpx.AsyncClient
    payloads: list[Any] = [{"keys": []}, ["list"]]

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(
            lambda r: httpx.Response(200, json=payloads.pop(0))
        )
        return real(*args, **kwargs)

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)
    provider = JwtJwksAuthProvider()
    assert await provider._fetch_jwks("https://idp/jwks") == {"keys": []}
    with pytest.raises(AuthenticationError, match="invalid"):
        await provider._fetch_jwks("https://idp/jwks")


# ----------------------------------------------------------- cache behaviour


@pytest.mark.asyncio
async def test_refresh_uses_cache_until_forced(
    monkeypatch: pytest.MonkeyPatch, clerk: None
) -> None:
    _, jwk = _material("k1")
    provider = JwtJwksAuthProvider()
    fetches = 0

    async def fetch(url: str) -> dict[str, Any]:
        nonlocal fetches
        fetches += 1
        return {"keys": [jwk]}

    monkeypatch.setattr(provider, "_fetch_jwks", fetch)
    assert provider._is_cache_valid() is False
    await provider._refresh_jwks(jwks_url="u", force=False)
    await provider._refresh_jwks(jwks_url="u", force=False)
    assert fetches == 1 and provider._is_cache_valid() is True
    await provider._refresh_jwks(jwks_url="u", force=True)
    assert fetches == 2
    assert await provider._resolve_jwk(jwks_url="u", kid="k1") == jwk
    assert fetches == 2
    provider._jwks_cache_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert provider._is_cache_valid() is False
    with pytest.raises(AuthenticationError, match="unknown"):
        await provider._resolve_jwk(jwks_url="u", kid="missing")
    assert fetches == 4  # expired refresh + forced rotation refresh


# ----------------------------------------------------------- token validation


async def _decode(monkeypatch: pytest.MonkeyPatch, token: str, jwk: dict[str, Any] | None) -> Any:
    provider = JwtJwksAuthProvider()

    async def fetch(url: str) -> dict[str, Any]:
        return {"keys": [jwk or {"kid": "other"}]}

    monkeypatch.setattr(provider, "_fetch_jwks", fetch)
    return await provider._decode_and_validate_claims(token)


@pytest.mark.asyncio
async def test_decode_rejects_malformed_tokens(
    monkeypatch: pytest.MonkeyPatch, clerk: None
) -> None:
    key, jwk = _material("k1")
    with pytest.raises(AuthenticationError, match="Invalid token format"):
        await _decode(monkeypatch, "not-a-jwt", jwk)
    with pytest.raises(AuthenticationError, match="key id is missing"):
        await _decode(monkeypatch, _token(key, kid=None), jwk)
    hs = jwt.encode({"sub": "x"}, "s" * 40, algorithm="HS256", headers={"kid": "k1"})
    with pytest.raises(AuthenticationError, match="Unsupported token algorithm"):
        await _decode(monkeypatch, hs, jwk)


@pytest.mark.asyncio
async def test_decode_maps_claim_errors(monkeypatch: pytest.MonkeyPatch, clerk: None) -> None:
    key, jwk = _material("k1")
    expect = {
        "Token has expired": {"exp": 1},
        "Invalid token issuer": {"iss": "https://evil"},
        "Invalid token audience": {"aud": "someone-else"},
        "Token claim 'sub' is missing": {"sub": None},
    }
    for message, override in expect.items():
        with pytest.raises(AuthenticationError, match=message):
            await _decode(monkeypatch, _token(key, **override), jwk)

    other_key, _ = _material("k1")
    with pytest.raises(AuthenticationError, match="Invalid token signature"):
        await _decode(monkeypatch, _token(other_key), jwk)

    provider_name, claims = await _decode(monkeypatch, _token(key), jwk)
    assert provider_name == "clerk" and claims["sub"] == "ext-1"


@pytest.mark.asyncio
async def test_decode_rejects_unusable_jwk(monkeypatch: pytest.MonkeyPatch, clerk: None) -> None:
    key, _ = _material("k1")
    broken = {"kid": "k1", "kty": "bogus"}
    with pytest.raises(AuthenticationError, match="signing key is invalid"):
        await _decode(monkeypatch, _token(key), broken)


# ----------------------------------------------------------- authenticate


async def _user_with_orgs(db: AsyncSession, *, ext: str) -> tuple[User, Organization, Organization]:
    org_a = Organization(name="A", slug=f"a-{uuid4().hex[:8]}")
    org_b = Organization(name="B", slug=f"b-{uuid4().hex[:8]}")
    db.add_all([org_a, org_b])
    await db.flush()
    user = User(organization_id=org_a.id, external_auth_id=ext, email="db@example.com")
    db.add(user)
    await db.flush()
    db.add_all(
        [
            OrganizationMember(
                organization_id=org_a.id, user_id=user.id, role=OrganizationRole.admin.value
            ),
            OrganizationMember(
                organization_id=org_b.id, user_id=user.id, role=OrganizationRole.member.value
            ),
        ]
    )
    await db.commit()
    return user, org_a, org_b


@pytest.mark.asyncio
async def test_authenticate_resolves_user_by_uuid_and_token_org(
    monkeypatch: pytest.MonkeyPatch, clerk: None, db_session: AsyncSession
) -> None:
    user, org_a, org_b = await _user_with_orgs(db_session, ext="ext-uuid")
    key, jwk = _material("k1")
    provider = JwtJwksAuthProvider()

    async def fetch(url: str) -> dict[str, Any]:
        return {"keys": [jwk]}

    monkeypatch.setattr(provider, "_fetch_jwks", fetch)
    token = _token(key, sub=str(user.id), org_id=str(org_b.id))
    principal = await provider.authenticate(
        _request({"authorization": f"Bearer {token}"}), db_session
    )
    assert principal.user_id == str(user.id)
    assert principal.organization_id == str(org_b.id)
    assert principal.roles == [OrganizationRole.member.value]
    assert principal.email == "db@example.com"

    # Header org wins over token org_id claim.
    principal = await provider.authenticate(
        _request({"authorization": f"Bearer {token}", "x-organization-id": str(org_a.id)}),
        db_session,
    )
    assert principal.organization_id == str(org_a.id)
    assert principal.roles == [OrganizationRole.admin.value]


@pytest.mark.asyncio
async def test_authenticate_denies_unknown_and_cross_org(
    monkeypatch: pytest.MonkeyPatch, clerk: None, db_session: AsyncSession
) -> None:
    user, _, _ = await _user_with_orgs(db_session, ext="ext-x")
    lonely = User(
        organization_id=user.organization_id, external_auth_id="ext-lonely", email="l@example.com"
    )
    db_session.add(lonely)
    await db_session.commit()
    key, jwk = _material("k1")
    provider = JwtJwksAuthProvider()

    async def fetch(url: str) -> dict[str, Any]:
        return {"keys": [jwk]}

    monkeypatch.setattr(provider, "_fetch_jwks", fetch)

    def req(token: str, **extra: str) -> Request:
        return _request({"authorization": f"Bearer {token}", **extra})

    with pytest.raises(AuthenticationError, match="Unknown principal"):
        await provider.authenticate(req(_token(key, sub="ghost")), db_session)
    with pytest.raises(AuthenticationError, match="subject is missing"):
        await provider.authenticate(req(_token(key, sub="   ")), db_session)
    with pytest.raises(AuthorizationError, match="No organization membership"):
        await provider.authenticate(req(_token(key, sub="ext-lonely")), db_session)
    with pytest.raises(AuthorizationError, match="Cross-organization"):
        await provider.authenticate(
            req(_token(key, sub="ext-x"), **{"x-organization-id": str(uuid4())}), db_session
        )
