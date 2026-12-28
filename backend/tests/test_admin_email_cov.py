# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.interfaces.http import admin_email
from app.models.email import EmailDeliveryLog
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/email/test-send"


def _payload(template_name: str) -> dict[str, Any]:
    return {
        "recipient_email": "test@example.com",
        "event_type": "invite_received",
        "template_name": template_name,
        "subject": "Hello",
        "context": {},
    }


async def _log_count(db_session: AsyncSession) -> int:
    return int(await db_session.scalar(select(func.count()).select_from(EmailDeliveryLog)) or 0)


@pytest.mark.asyncio
async def test_test_send_reports_template_render_errors_without_sending(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(settings, "email_provider", "console")
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)

    # A template outside the allowlist is rejected before any rendering or sending.
    r = await cov_client.post(URL, headers=headers, json=_payload("does_not_exist.html"))
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "unknown_template"
    assert await _log_count(db_session) == 0

    # A render failure returns a safe 422 without leaking the exception and sends nothing.
    def _boom(template_name: str, context: dict[str, object], **_: object) -> str:
        raise RuntimeError("secret internal render detail")

    monkeypatch.setattr(admin_email, "render_email", _boom)
    r = await cov_client.post(URL, headers=headers, json=_payload("invite.html"))
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "template_render_failed"
    assert "secret internal render detail" not in r.text
    assert await _log_count(db_session) == 0

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.post(URL, headers=member_headers, json=_payload("invite.html"))
    assert r.status_code == 403
