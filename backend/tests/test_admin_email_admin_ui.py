"""Email administration API for the admin UI (R09-05, v090-C1)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import redis_client as redis_module
from app.core.config import Environment, RateLimitRedisFailureMode, settings
from app.domains.email.account.catalog import ACCOUNT_TEMPLATES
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
    # The two layouts are no message on their own; every account email uses the second one.
    layouts = {"base.html", "account_message.html"}
    assert set(EMAIL_TEMPLATE_ALLOWLIST) == (set(on_disk) - layouts) | set(ACCOUNT_TEMPLATES)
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
    def _boom(name: str, context: dict[str, object], **_: object) -> str:
        raise RuntimeError("internal path /srv/templates leaked")

    monkeypatch.setattr(admin_email, "render_email", _boom)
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


@pytest.mark.asyncio
async def test_preview_shows_sample_data_in_the_chosen_language(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, org = await _seed_admin(db_session)
    url, headers = "/api/v1/admin/email/preview", _headers(user, org)
    body = {"template_name": "role_changed.html", "language": "de"}
    preview = await email_client.post(url, json=body, headers=headers)
    assert preview.status_code == 200
    assert preview.json()["subject"] == "Ihre Rolle wurde geändert: Example Company"
    assert "Sam Sample" in preview.json()["text"] and 'lang="de"' in preview.json()["html"]
    own = await email_client.post(
        url, json={**body, "context": {"org_name": "ACME"}}, headers=headers
    )
    assert own.json()["subject"] == "Ihre Rolle wurde geändert: ACME"
    # A link of a sample leads to the page, never with a token.
    reset = await email_client.post(
        url, json={"template_name": "password_reset.html"}, headers=headers
    )
    assert "/reset-password" in reset.json()["html"] and "token" not in reset.json()["html"]
    unknown = await email_client.post(url, json={**body, "language": "xx"}, headers=headers)
    assert unknown.status_code == 422


@pytest.mark.asyncio
async def test_test_send_uses_the_event_of_the_template_and_both_forms(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from app.domains.email.providers import factory
    from tests.account_recovery_support import CapturingProvider

    provider = CapturingProvider()
    monkeypatch.setattr(factory, "build_email_provider", lambda: provider)
    user, org = await _seed_admin(db_session)
    sent = await email_client.post(
        "/api/v1/admin/email/test-send",
        json={**_send_body("someone@example.com"), "template_name": "mfa_reset.html"},
        headers=_headers(user, org),
    )
    assert sent.status_code == 200, sent.text
    assert "Sam Sample" in str(provider.messages[0].text_body)
    log = (await db_session.execute(select(EmailDeliveryLog))).scalar_one()
    assert log.event_type == "mfa_changed"
    assert "someone@example.com" not in caplog.text


@pytest.mark.asyncio
async def test_only_informational_account_emails_can_be_turned_off(
    email_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    user, org = await _seed_admin(db_session)
    url, headers = "/api/v1/admin/email/preferences/me", _headers(user, org)
    items = (await email_client.get(url, headers=headers)).json()["items"]
    mandatory = {item["event_type"]: item["mandatory"] for item in items}
    assert not mandatory["account_welcome"] and not mandatory["invitation_accepted"]
    for event_type, expected in (("account_welcome", 200), ("role_changed", 422)):
        response = await email_client.put(
            url, json={"event_type": event_type, "email_enabled": False}, headers=headers
        )
        assert response.status_code == expected
