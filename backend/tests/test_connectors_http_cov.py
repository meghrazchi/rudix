# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.services.connector_service import ConnectorPlatformDisabledError
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorSyncBlockedError,
    OAuthLifecycleError,
    OAuthRefreshError,
    OAuthStateValidationError,
)
from app.domains.connectors.services.permission_review_service import (
    PermissionReviewNotFoundError,
)
from app.interfaces.http import connectors as connectors_http
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/connectors"


class _FakeService:
    """Stands in for ConnectorOAuthLifecycleService; each method can be told to raise."""

    def __init__(self) -> None:
        self.raises: dict[str, Exception] = {}
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.connection_id = uuid4()

    def _hit(self, name: str, kwargs: dict[str, Any]) -> None:
        self.calls.append((name, kwargs))
        if name in self.raises:
            raise self.raises[name]

    async def begin_connect(self, db: object, **kwargs: Any) -> SimpleNamespace:
        self._hit("begin_connect", kwargs)
        return SimpleNamespace(
            state="state-123",
            authorization_url="https://idp.example/authorize?state=state-123",
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            scopes=["read"],
        )

    def _connection(self) -> SimpleNamespace:
        return SimpleNamespace(
            id=self.connection_id,
            display_name="Eng wiki",
            external_account_id="acct-1",
            status="active",
            auth_config_json={"provider_key": "confluence", "site_url": "https://x.test"},
            provider=SimpleNamespace(key="confluence"),
        )

    async def complete_callback_public(self, db: object, **kwargs: Any) -> SimpleNamespace:
        self._hit("complete_callback_public", kwargs)
        return self._connection()

    async def complete_callback(self, db: object, **kwargs: Any) -> SimpleNamespace:
        self._hit("complete_callback", kwargs)
        return self._connection()

    async def refresh_oauth_credential(self, db: object, **kwargs: Any) -> SimpleNamespace:
        self._hit("refresh_oauth_credential", kwargs)
        return SimpleNamespace(
            scopes=["read", "write"], expires_at=datetime(2031, 5, 5, tzinfo=UTC)
        )

    async def delete_connection(self, db: object, **kwargs: Any) -> None:
        self._hit("delete_connection", kwargs)

    async def disconnect(self, db: object, **kwargs: Any) -> dict[str, Any]:
        self._hit("disconnect", kwargs)
        return {
            "connection_id": str(kwargs["connection_id"]),
            "status": "disconnected",
            "disabled_sync_jobs": 2,
            "remote_revoked_token_count": 1,
        }

    async def diagnostics(self, db: object, **kwargs: Any) -> dict[str, Any]:
        self._hit("diagnostics", kwargs)
        return {
            "connection_id": str(kwargs["connection_id"]),
            "provider_key": "confluence",
            "status": "active",
            "error_message": None,
            "auth_type": "oauth2",
            "credential_status": "active",
            "credential_version": 3,
            "credential_fingerprint": "abc123",
            "scopes": ["read"],
            "expires_at": None,
            "metadata": {},
        }


@pytest.fixture
def fake_service(monkeypatch: pytest.MonkeyPatch) -> _FakeService:
    svc = _FakeService()
    monkeypatch.setattr(connectors_http, "_service", lambda: svc)
    monkeypatch.setattr(connectors_http, "_ensure_default_sync_job", AsyncMock())
    monkeypatch.setattr(connectors_http._setup_service, "is_complete", AsyncMock(return_value=True))
    return svc


@pytest.mark.asyncio
async def test_oauth_connect_success_and_lifecycle_error(
    cov_client: AsyncClient, db_session: AsyncSession, fake_service: _FakeService
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    payload = {
        "provider_key": "confluence",
        "redirect_uri": "https://app.example/cb",
        "requested_scopes": ["read"],
        "display_name": "Eng wiki",
    }
    r = await cov_client.post(f"{BASE}/oauth/connect", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "state": "state-123",
        "authorization_url": "https://idp.example/authorize?state=state-123",
        "expires_at": "2030-01-01T00:00:00+00:00",
        "scopes": ["read"],
    }
    name, kwargs = fake_service.calls[0]
    assert name == "begin_connect"
    assert str(kwargs["organization_id"]) == str(org.id)
    assert str(kwargs["user_id"]) == str(user.id)
    assert kwargs["provider_key"] == "confluence"

    fake_service.raises["begin_connect"] = OAuthLifecycleError("unsupported provider")
    r = await cov_client.post(f"{BASE}/oauth/connect", headers=headers, json=payload)
    assert r.status_code == 422
    assert r.json()["detail"] == "unsupported provider"


@pytest.mark.asyncio
async def test_public_oauth_callback_redirects_or_rejects(
    cov_client: AsyncClient, fake_service: _FakeService
) -> None:
    r = await cov_client.get(
        f"{BASE}/oauth/callback", params={"state": "s", "code": "c"}, follow_redirects=False
    )
    assert r.status_code == 302
    assert r.headers["location"].endswith(f"/connectors/{fake_service.connection_id}")
    assert fake_service.calls[-1][1] == {"state": "s", "code": "c", "error": None}

    fake_service.raises["complete_callback_public"] = OAuthStateValidationError("bad state")
    r = await cov_client.get(f"{BASE}/oauth/callback", params={"state": "s"})
    assert r.status_code == 400 and r.json()["detail"] == "bad state"

    fake_service.raises["complete_callback_public"] = OAuthLifecycleError("provider said no")
    r = await cov_client.get(f"{BASE}/oauth/callback", params={"state": "s", "error": "denied"})
    assert r.status_code == 400 and r.json()["detail"] == "provider said no"


@pytest.mark.asyncio
async def test_authenticated_oauth_callback(
    cov_client: AsyncClient, db_session: AsyncSession, fake_service: _FakeService
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    r = await cov_client.post(
        f"{BASE}/oauth/callback", headers=headers, json={"state": "s", "code": "c"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["id"] == str(fake_service.connection_id)
    assert r.json()["provider_key"] == "confluence"
    assert r.json()["status"] == "active"
    assert str(fake_service.calls[-1][1]["organization_id"]) == str(org.id)
    connectors_http._ensure_default_sync_job.assert_awaited_once()
    # While the admin still has to choose what to sync, no job is created.
    connectors_http._setup_service.is_complete.return_value = False
    r = await cov_client.post(f"{BASE}/oauth/callback", headers=headers, json={"state": "s"})
    assert r.status_code == 200
    connectors_http._ensure_default_sync_job.assert_awaited_once()

    fake_service.raises["complete_callback"] = OAuthStateValidationError("expired")
    r = await cov_client.post(f"{BASE}/oauth/callback", headers=headers, json={"state": "s"})
    assert r.status_code == 400 and r.json()["detail"] == "expired"
    fake_service.raises["complete_callback"] = OAuthLifecycleError("exchange failed")
    r = await cov_client.post(f"{BASE}/oauth/callback", headers=headers, json={"state": "s"})
    assert r.status_code == 400 and r.json()["detail"] == "exchange failed"
    assert (await cov_client.post(f"{BASE}/oauth/callback", json={"state": "s"})).status_code == 401


@pytest.mark.asyncio
async def test_refresh_delete_disconnect_and_diagnostics(
    cov_client: AsyncClient, db_session: AsyncSession, fake_service: _FakeService
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    cid = uuid4()

    r = await cov_client.post(f"{BASE}/{cid}/refresh", headers=headers)
    assert r.status_code == 200
    assert r.json() == {
        "credential_status": "active",
        "scopes": ["read", "write"],
        "expires_at": "2031-05-05T00:00:00+00:00",
    }
    for exc in (
        OAuthRefreshError("refresh token revoked"),
        ConnectorSyncBlockedError("blocked"),
        OAuthLifecycleError("generic"),
    ):
        fake_service.raises["refresh_oauth_credential"] = exc
        r = await cov_client.post(f"{BASE}/{cid}/refresh", headers=headers)
        assert r.status_code == 409
        assert r.json()["detail"] == str(exc)

    assert (
        await cov_client.delete(f"{BASE}/connections/{cid}", headers=headers)
    ).status_code == 204
    assert fake_service.calls[-1][0] == "delete_connection"
    assert fake_service.calls[-1][1]["connection_id"] == cid

    r = await cov_client.post(f"{BASE}/{cid}/disconnect", headers=headers)
    assert r.status_code == 200
    assert r.json()["disabled_sync_jobs"] == 2
    assert r.json()["remote_revoked_token_count"] == 1
    assert fake_service.calls[-1][0] == "disconnect"

    r = await cov_client.get(f"{BASE}/{cid}/diagnostics", headers=headers)
    assert r.status_code == 200
    assert r.json()["credential_fingerprint"] == "abc123"
    assert r.json()["connection_id"] == str(cid)
    assert (await cov_client.get(f"{BASE}/{cid}/diagnostics")).status_code == 401


@pytest.mark.asyncio
async def test_platform_disabled_blocks_mutations(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    fake_service: _FakeService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _disabled() -> None:
        raise ConnectorPlatformDisabledError("Connector platform is disabled")

    monkeypatch.setattr(connectors_http, "ensure_connector_platform_enabled", _disabled)
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    cid = uuid4()
    for method, url, body in (
        ("post", f"{BASE}/oauth/connect", {"provider_key": "x", "redirect_uri": "https://a"}),
        ("post", f"{BASE}/{cid}/refresh", None),
        ("delete", f"{BASE}/connections/{cid}", None),
        ("post", f"{BASE}/{cid}/disconnect", None),
        ("post", f"{BASE}/oauth/callback", {"state": "s"}),
    ):
        kwargs: dict[str, Any] = {"headers": headers}
        if body is not None:
            kwargs["json"] = body
        r = await getattr(cov_client, method)(url, **kwargs)
        assert r.status_code == 503, url
        assert r.json()["detail"] == "Connector platform is disabled"
    r = await cov_client.get(f"{BASE}/oauth/callback", params={"state": "s"})
    assert r.status_code == 503
    assert fake_service.calls == []


class _FakeReviewService:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error

    def _review(self, connection_id: object, confirmed: bool) -> SimpleNamespace:
        now = datetime(2030, 2, 2, tzinfo=UTC)
        return SimpleNamespace(
            id=uuid4(),
            connection_id=connection_id,
            is_confirmed=confirmed,
            is_broad_scope=True,
            scope_warnings_json=[
                {"code": "broad_scope", "scope": "files:all", "message": "Broad scope"}
            ],
            permission_snapshot_json={"scopes": ["files:all"], "api_token": "tok-secret"},
            reviewed_by_user_id=uuid4() if confirmed else None,
            reviewed_at=now if confirmed else None,
            created_at=now,
            updated_at=now,
        )

    async def get_or_create(self, db: object, **kw: Any) -> SimpleNamespace:
        if self.error:
            raise self.error
        return self._review(kw["connection_id"], False)

    async def confirm(self, db: object, **kw: Any) -> SimpleNamespace:
        if self.error:
            raise self.error
        return self._review(kw["connection_id"], True)


@pytest.mark.asyncio
async def test_permission_review_routes(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    cid = uuid4()
    monkeypatch.setattr(connectors_http, "_review_service", lambda: _FakeReviewService())
    monkeypatch.setattr(AsyncSession, "refresh", AsyncMock())

    r = await cov_client.get(f"{BASE}/{cid}/permission-review", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["connection_id"] == str(cid)
    assert body["is_confirmed"] is False and body["reviewed_by_user_id"] is None
    assert body["scope_warnings"][0]["code"] == "broad_scope"
    assert "tok-secret" not in r.text

    r = await cov_client.post(f"{BASE}/{cid}/permission-review/confirm", headers=headers)
    assert r.status_code == 200
    assert r.json()["is_confirmed"] is True
    assert r.json()["reviewed_by_user_id"] is not None
    assert r.json()["reviewed_at"].startswith("2030-02-02")

    err = PermissionReviewNotFoundError("Connection not found")
    monkeypatch.setattr(connectors_http, "_review_service", lambda: _FakeReviewService(err))
    for method, suffix in (("get", ""), ("post", "/confirm")):
        r = await getattr(cov_client, method)(
            f"{BASE}/{cid}/permission-review{suffix}", headers=headers
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "Connection not found"


@pytest.mark.asyncio
async def test_available_connections_for_members_and_connection_detail_404(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, member_headers = await seed_principal(db_session, OrganizationRole.member)
    r = await cov_client.get(f"{BASE}/available", headers=member_headers)
    assert r.status_code == 200
    assert r.json() == {"items": [], "total": 0}

    _, _, admin_headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.get(f"{BASE}/available", headers=admin_headers)
    assert r.json()["total"] == 0
    r = await cov_client.get(f"{BASE}/connections/{uuid4()}", headers=admin_headers)
    assert r.status_code == 404
    assert r.json()["detail"] == "Connector connection not found"
    assert (await cov_client.get(f"{BASE}/connections", headers=member_headers)).status_code == 403
