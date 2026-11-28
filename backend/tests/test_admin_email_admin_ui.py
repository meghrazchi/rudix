"""Email administration API for the admin UI (R09-05, v090-C1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import redis_client as redis_module
from app.core.config import Environment, RateLimitRedisFailureMode, settings
from app.domains.email.services.template_service import EMAIL_TEMPLATE_ALLOWLIST
from app.interfaces.http import admin_email
from app.models.email import EmailDeliveryLog
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.user import User
from tests.redis_fakes import FakeRedis
from tests.test_email_system_f251 import (
    _make_token,
    _seed_admin,
    email_client,  # noqa: F401
)

_TEMPLATES_DIR = Path(admin_email.__file__).resolve().parents[2] / "domains" / "email" / "templates"


def _headers(user: User, org: Organization) -> dict[str, str]:
    return {"Authorization": f"Bearer {_make_token(user, org)}"}


def _log(
    org: Organization,
    user: User,
    *,
    status: str,
    event_type: str = "invite_received",
    recipient: str = "someone@example.com",
    created_at: datetime | None = None,
) -> EmailDeliveryLog:
    return EmailDeliveryLog(
        id=uuid4(),
        organization_id=org.id,
        user_id=user.id,
        event_type=event_type,
        recipient_email=recipient,
        subject="Subject",
        provider="console",
        status=status,
        attempt_count=1,
        created_at=created_at or datetime.now(UTC),
    )


def _send_body(recipient: str) -> dict[str, object]:
    return {
        "recipient_email": recipient,
        "event_type": "invite_received",
        "template_name": "invite.html",
        "subject": "Test",
        "context": {},
    }


@pytest.mark.asyncio
async def test_status_reports_provider_without_secret_values(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "email_provider", "resend")
    monkeypatch.setattr(settings, "resend_api_key", SecretStr("re_super_secret_value"))
    monkeypatch.setattr(settings, "email_reply_to", "help@example.com")
    user, org = await _seed_admin(db_session)
    other_user, other_org = await _seed_admin(db_session)
    db_session.add_all(
        [
            _log(org, user, status="sent"),
            _log(org, user, status="sent"),
            _log(org, user, status="failed"),
            _log(org, user, status="queued"),
            _log(org, user, status="sent", created_at=datetime.now(UTC) - timedelta(days=2)),
            _log(other_org, other_user, status="failed"),
        ]
    )
    await db_session.commit()

    response = await email_client.get("/api/v1/admin/email/status", headers=_headers(user, org))
    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "resend"
    assert body["provider_configured"] is True
    assert body["reply_to_set"] is True
    assert body["test_send_restricted_to_self"] is False
    assert body["deliveries_24h"] == {"sent": 2, "failed": 1, "queued": 1}
    assert "re_super_secret_value" not in response.text
    assert "help@example.com" not in response.text


@pytest.mark.parametrize(
    ("provider", "attribute", "value", "expected"),
    [
        ("resend", "resend_api_key", None, False),
        ("postmark", "postmark_server_token", None, False),
        ("postmark", "postmark_server_token", SecretStr("pm"), True),
        ("smtp", "smtp_host", "smtp.example.com", True),
        ("console", "email_reply_to", None, True),
    ],
)
def test_provider_configured_per_provider(
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    attribute: str,
    value: object,
    expected: bool,
) -> None:
    monkeypatch.setattr(settings, "email_provider", provider)
    monkeypatch.setattr(settings, attribute, value)
    assert admin_email._provider_configured() is expected


@pytest.mark.asyncio
async def test_template_allowlist_excludes_base_and_gates_preview(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    on_disk = sorted(path.name for path in _TEMPLATES_DIR.glob("*.html"))
    # base.html is the layout; the A1 account-recovery templates carry one-time links and are
    # sent by the auth flows only, never previewed or test-sent from the admin console.
    system_only = {"base.html", "password_changed.html", "password_reset.html", "verify_email.html"}
    assert sorted(EMAIL_TEMPLATE_ALLOWLIST) == [name for name in on_disk if name not in system_only]
    for name in system_only - {"base.html"}:
        assert name not in EMAIL_TEMPLATE_ALLOWLIST
    user, org = await _seed_admin(db_session)

    listed = await email_client.get("/api/v1/admin/email/templates", headers=_headers(user, org))
    assert listed.status_code == 200
    names = [item["name"] for item in listed.json()["items"]]
    assert "base.html" not in names
    assert "invite.html" in names

    base = await email_client.post(
        "/api/v1/admin/email/preview",
        json={"template_name": "base.html", "context": {}},
        headers=_headers(user, org),
    )
    assert base.status_code == 422
    assert base.json()["detail"]["code"] == "unknown_template"

    send_base = await email_client.post(
        "/api/v1/admin/email/test-send",
        json={**_send_body("x@example.com"), "template_name": "base.html"},
        headers=_headers(user, org),
    )
    assert send_base.status_code == 422


@pytest.mark.asyncio
async def test_preview_render_error_is_safe(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(name: str, context: dict[str, object]) -> str:
        raise RuntimeError("internal path /srv/templates leaked")

    monkeypatch.setattr(admin_email, "render_email_template", _boom)
    user, org = await _seed_admin(db_session)
    response = await email_client.post(
        "/api/v1/admin/email/preview",
        json={"template_name": "invite.html", "context": {}},
        headers=_headers(user, org),
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "template_render_failed"
    assert "/srv/templates" not in response.text


@pytest.mark.both_dialects
@pytest.mark.asyncio
async def test_delivery_logs_filters_and_typed_shape(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, org = await _seed_admin(db_session)
    other_user, other_org = await _seed_admin(db_session)
    old = datetime.now(UTC) - timedelta(days=10)
    db_session.add_all(
        [
            _log(org, user, status="sent", recipient="Alice@Example.com"),
            _log(org, user, status="failed", recipient="alice@example.com"),
            _log(org, user, status="failed", event_type="security_alert", recipient="bob@x.io"),
            _log(org, user, status="sent", recipient="carol@x.io", created_at=old),
            _log(other_org, other_user, status="failed", recipient="alice@example.com"),
        ]
    )
    await db_session.commit()
    headers = _headers(user, org)

    async def _get(**params: object) -> dict:
        response = await email_client.get(
            "/api/v1/admin/email/delivery-logs", params=params, headers=headers
        )
        assert response.status_code == 200, response.text
        return response.json()

    everything = await _get()
    assert everything["total"] == 4
    assert set(everything["items"][0]) == {
        "id",
        "event_type",
        "recipient_email",
        "subject",
        "provider",
        "status",
        "attempt_count",
        "provider_message_id",
        "created_at",
    }
    assert (await _get(status="failed"))["total"] == 2
    assert (await _get(event_type="security_alert"))["total"] == 1
    assert (await _get(recipient="ALICE@example.COM"))["total"] == 2
    assert (await _get(recipient="alice"))["total"] == 0
    recent_from = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert (await _get(**{"from": recent_from}))["total"] == 3
    old_to = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    assert (await _get(to=old_to))["total"] == 1
    paged = await _get(limit=1, offset=1)
    assert len(paged["items"]) == 1
    assert paged["total"] == 4
    clamped = await _get(limit=500)
    assert clamped["limit"] == 200

    bad = await email_client.get(
        "/api/v1/admin/email/delivery-logs", params={"status": "nope"}, headers=headers
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_production_test_send_only_to_own_address(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "environment", Environment.production)
    monkeypatch.setattr(settings, "email_provider", "console")
    user, org = await _seed_admin(db_session)

    other = await email_client.post(
        "/api/v1/admin/email/test-send",
        json=_send_body("someone-else@example.com"),
        headers=_headers(user, org),
    )
    assert other.status_code == 403
    assert other.json()["detail"]["code"] == "test_send_recipient_restricted"

    own = await email_client.post(
        "/api/v1/admin/email/test-send",
        json=_send_body(user.email.upper()),
        headers=_headers(user, org),
    )
    assert own.status_code == 200, own.text
    assert own.json()["sent"] is True

    status_body = (
        await email_client.get("/api/v1/admin/email/status", headers=_headers(user, org))
    ).json()
    assert status_body["test_send_restricted_to_self"] is True


@pytest.mark.asyncio
async def test_test_send_is_rate_limited_per_user(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "email_provider", "console")
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_disable_in_test", False)
    monkeypatch.setattr(settings, "rate_limit_admin_requests", 1)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", RateLimitRedisFailureMode.open)
    monkeypatch.setattr(redis_module, "redis_client", FakeRedis())
    user, org = await _seed_admin(db_session)

    first = await email_client.post(
        "/api/v1/admin/email/test-send",
        json=_send_body("a@example.com"),
        headers=_headers(user, org),
    )
    second = await email_client.post(
        "/api/v1/admin/email/test-send",
        json=_send_body("a@example.com"),
        headers=_headers(user, org),
    )
    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["Retry-After"]


@pytest.mark.asyncio
async def test_member_is_forbidden_from_admin_email_routes(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, org = await _seed_admin(db_session, role=OrganizationRole.member)
    headers = _headers(user, org)
    for path in ("status", "templates", "delivery-logs"):
        response = await email_client.get(f"/api/v1/admin/email/{path}", headers=headers)
        assert response.status_code == 403, path
    preview = await email_client.post(
        "/api/v1/admin/email/preview", json={"template_name": "invite.html"}, headers=headers
    )
    assert preview.status_code == 403

    prefs = await email_client.get("/api/v1/admin/email/preferences/me", headers=headers)
    assert prefs.status_code == 200
    items = {item["event_type"]: item for item in prefs.json()["items"]}
    assert items["security_alert"]["mandatory"] is True
    assert items["security_alert"]["email_enabled"] is True
    assert items["upload_failed"]["mandatory"] is False

    update = await email_client.put(
        "/api/v1/admin/email/preferences/me",
        json={"event_type": "upload_failed", "email_enabled": False},
        headers=headers,
    )
    assert update.status_code == 200
    assert update.json() == {
        "event_type": "upload_failed",
        "email_enabled": False,
        "mandatory": False,
    }
