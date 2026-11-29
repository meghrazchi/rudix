from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import dependencies as dep
from app.auth.errors import AuthenticationError
from app.auth.models import AuthenticatedPrincipal
from app.auth.usage_touch import UsageTouchKind
from app.domains.api_keys.services.api_keys_service import SCOPE_TO_PERMISSIONS, ApiKeysService
from app.domains.service_accounts.services.service_accounts_service import ServiceAccountsService
from app.models.api_key import ApiKey
from app.models.organization import Organization
from app.models.service_account import ServiceAccount, ServiceAccountToken


def _request(
    headers: dict[str, str] | None = None, client: tuple[str, int] | None = None
) -> Request:
    scope: dict[str, Any] = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
    }
    if client is not None:
        scope["client"] = client
    return Request(scope)


@pytest.fixture
def touches(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    recorded: list[Any] = []

    async def fake_record(batch: list[Any]) -> None:
        recorded.extend(batch)

    monkeypatch.setattr(dep, "record_touches", fake_record)
    return recorded


# ------------------------------------------------------------------ small helpers


def test_active_organization_id_validation() -> None:
    org = uuid4()
    principal = AuthenticatedPrincipal(user_id="u", organization_id=str(org), auth_provider="app")
    assert dep._active_organization_id(principal) == org
    for value, detail in ((None, "No active organization"), ("nope", "invalid")):
        bad = AuthenticatedPrincipal(user_id="u", organization_id=value, auth_provider="app")
        with pytest.raises(HTTPException) as exc:
            dep._active_organization_id(bad)
        assert exc.value.status_code == 403 and detail in exc.value.detail


def test_document_id_and_unauthorized_helpers() -> None:
    doc_id = uuid4()
    assert dep._parse_document_id(str(doc_id)) == doc_id
    with pytest.raises(HTTPException) as exc:
        dep._parse_document_id("nope")
    assert exc.value.status_code == 404 and exc.value.detail == "Document not found"
    err = dep._unauthorized("bad token")
    assert err.status_code == 401 and err.headers == {"WWW-Authenticate": "Bearer"}


# ------------------------------------------------------------------ API keys


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="Dep", slug=f"dep-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _api_key(
    db: AsyncSession,
    org: Organization,
    *,
    status: str = "active",
    expires_at: datetime | None = None,
) -> tuple[ApiKey, str]:
    raw = f"rudix_{uuid4().hex}"
    key = ApiKey(
        organization_id=org.id,
        name="k",
        key_prefix=raw[:12],
        key_hash=ApiKeysService.hash_key(raw),
        scopes=["documents:read", "unknown:scope"],
        status=status,
        expires_at=expires_at,
    )
    db.add(key)
    await db.flush()
    return key, raw


@pytest.mark.asyncio
async def test_api_key_authentication_builds_scoped_principal(
    db_session: AsyncSession, touches: list[Any]
) -> None:
    org = await _org(db_session)
    key, raw = await _api_key(db_session, org)
    principal = await dep.authenticate_bearer_request(
        _request(
            {"authorization": f"Bearer {raw}", "x-forwarded-for": "9.9.9.9, 10.0.0.1"},
            client=("1.1.1.1", 1),
        ),
        db_session,
    )
    assert principal.auth_provider == "api_key" and principal.roles == []
    assert principal.organization_id == str(org.id) and principal.api_key_id == str(key.id)
    assert principal.user_id == str(key.id)  # no creator: falls back to the key id
    assert principal.api_key_permissions == SCOPE_TO_PERMISSIONS["documents:read"]
    assert len(touches) == 1
    assert touches[0].kind == UsageTouchKind.api_key and touches[0].ip_address == "9.9.9.9"

    touches.clear()
    await dep.authenticate_bearer_request(
        _request({"authorization": f"Bearer {raw}"}, client=("1.1.1.1", 1)), db_session
    )
    assert touches[0].ip_address == "1.1.1.1"
    touches.clear()
    await dep.authenticate_bearer_request(_request({"authorization": f"Bearer {raw}"}), db_session)
    assert touches[0].ip_address is None


@pytest.mark.asyncio
async def test_api_key_rejections(db_session: AsyncSession, touches: list[Any]) -> None:
    org = await _org(db_session)
    _, revoked_raw = await _api_key(db_session, org, status="revoked")
    _, expired_raw = await _api_key(
        db_session, org, expires_at=datetime.now(UTC) - timedelta(days=1)
    )
    for raw, message in (
        (revoked_raw, "Invalid or revoked API key"),
        (f"rudix_{uuid4().hex}", "Invalid or revoked API key"),
        (expired_raw, "API key has expired"),
    ):
        with pytest.raises(AuthenticationError, match=message):
            await dep.authenticate_bearer_request(
                _request({"authorization": f"Bearer {raw}"}), db_session
            )
    assert touches == []


# ------------------------------------------------------------------ service accounts


async def _service_account(
    db: AsyncSession,
    org: Organization,
    *,
    active: bool = True,
    token_status: str = "active",
    expires_at: datetime | None = None,
) -> tuple[ServiceAccount, str]:
    account = ServiceAccount(
        organization_id=org.id, name="svc", scopes=["documents:read"], is_active=active
    )
    db.add(account)
    await db.flush()
    raw = ServiceAccountsService.generate_raw_token()
    db.add(
        ServiceAccountToken(
            service_account_id=account.id,
            organization_id=org.id,
            name="t",
            token_prefix=ServiceAccountsService.token_prefix(raw),
            token_hash=ServiceAccountsService.hash_token(raw),
            status=token_status,
            expires_at=expires_at,
        )
    )
    await db.flush()
    return account, raw


@pytest.mark.asyncio
async def test_service_account_authentication(db_session: AsyncSession, touches: list[Any]) -> None:
    org = await _org(db_session)
    account, raw = await _service_account(db_session, org)
    principal = await dep.authenticate_bearer_request(
        _request({"authorization": f"bearer {raw}", "x-forwarded-for": " 8.8.8.8 "}), db_session
    )
    assert principal.auth_provider == "service_account"
    assert principal.user_id == str(account.id) and principal.organization_id == str(org.id)
    assert principal.roles == []
    assert principal.api_key_permissions == SCOPE_TO_PERMISSIONS["documents:read"]
    kinds = [t.kind for t in touches]
    assert kinds == [UsageTouchKind.service_account_token, UsageTouchKind.service_account]
    assert touches[0].ip_address == "8.8.8.8" and touches[1].ip_address is None

    touches.clear()
    await dep.authenticate_bearer_request(
        _request({"authorization": f"Bearer {raw}"}, client=("2.2.2.2", 5)), db_session
    )
    assert touches[0].ip_address == "2.2.2.2"


@pytest.mark.asyncio
async def test_service_account_rejections(db_session: AsyncSession, touches: list[Any]) -> None:
    org = await _org(db_session)
    _, revoked = await _service_account(db_session, org, token_status="revoked")
    _, expired = await _service_account(
        db_session, org, expires_at=datetime.now(UTC) - timedelta(minutes=1)
    )
    _, inactive = await _service_account(db_session, org, active=False)
    for raw, message in (
        (revoked, "Invalid or revoked service account token"),
        (f"svc_{uuid4().hex}", "Invalid or revoked service account token"),
        (expired, "Service account token has expired"),
        (inactive, "inactive or does not exist"),
    ):
        with pytest.raises(AuthenticationError, match=message):
            await dep.authenticate_bearer_request(
                _request({"authorization": f"Bearer {raw}"}), db_session
            )
    assert touches == []


@pytest.mark.asyncio
async def test_get_current_principal_maps_errors_to_http(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.auth.errors import AuthorizationError

    async def deny(request: Request, session: AsyncSession) -> None:
        raise AuthorizationError("no membership")

    monkeypatch.setattr(dep, "authenticate_bearer_request", deny)
    with pytest.raises(HTTPException) as exc:
        await dep.get_current_principal(_request(), db_session)
    assert exc.value.status_code == 403 and exc.value.detail == "no membership"

    async def unauth(request: Request, session: AsyncSession) -> None:
        raise AuthenticationError("expired")

    monkeypatch.setattr(dep, "authenticate_bearer_request", unauth)
    with pytest.raises(HTTPException) as exc:
        await dep.get_current_principal(_request(), db_session)
    assert exc.value.status_code == 401 and exc.value.headers == {"WWW-Authenticate": "Bearer"}


# ------------------------------------------------------------------ require_roles


@pytest.mark.asyncio
async def test_require_roles_dependency() -> None:
    admin = AuthenticatedPrincipal(
        user_id="u", organization_id=str(uuid4()), roles=[" admin "], auth_provider="app"
    )
    member = AuthenticatedPrincipal(
        user_id="u", organization_id=str(uuid4()), roles=["member"], auth_provider="app"
    )
    check = dep.require_roles("admin", ["owner"], "  ", 5)  # type: ignore[arg-type]
    assert await check(admin) is admin
    with pytest.raises(HTTPException) as exc:
        await check(member)
    assert exc.value.status_code == 403
    # with no usable role names the dependency lets any authenticated principal through
    open_check = dep.require_roles("   ")
    assert await open_check(member) is member
