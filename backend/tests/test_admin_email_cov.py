# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/email/test-send"


@pytest.mark.asyncio
async def test_test_send_reports_template_render_errors_without_sending(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(settings, "email_provider", "console")
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)

    r = await cov_client.post(
        URL,
        headers=headers,
        json={
            "recipient_email": "test@example.com",
            "event_type": "invite_received",
            "template_name": "does_not_exist.html",
            "subject": "Hello",
            "context": {},
        },
    )
    assert r.status_code == 422
    assert r.json()["detail"].startswith("Template render error")

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.post(
        URL,
        headers=member_headers,
        json={
            "recipient_email": "test@example.com",
            "event_type": "invite_received",
            "template_name": "invite.html",
            "subject": "Hello",
            "context": {},
        },
    )
    assert r.status_code == 403
