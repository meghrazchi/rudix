"""Edge-case HTTP coverage for pipeline lookups and notification read-state toggles."""

from __future__ import annotations

from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from tests import test_notifications_api as notif
from tests import test_pipeline_api as pipe

pipeline_client = pipe.pipeline_client
notifications_client = notif.notifications_client


async def _pipe_headers(db):
    user, org, _ = await pipe._seed_principal(db)
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return pipe._auth_headers(token=token, organization_id=str(org.id))


@pytest.mark.asyncio
async def test_pipeline_resolve_requires_context_and_validates_type(pipeline_client, db_session):
    h = await _pipe_headers(db_session)

    r = await pipeline_client.get("/api/v1/pipeline/runs/resolve", headers=h)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "pipeline_context_required"

    r = await pipeline_client.get(
        "/api/v1/pipeline/runs/resolve",
        headers=h,
        params={"document_id": str(uuid4()), "run_type": "bogus.type"},
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_pipeline_type"


@pytest.mark.asyncio
async def test_pipeline_run_lookups_return_safe_404s(pipeline_client, db_session):
    h = await _pipe_headers(db_session)
    r = await pipeline_client.get(f"/api/v1/pipeline/runs/{uuid4()}", headers=h)
    assert r.status_code == 404 and r.json()["detail"] == "Pipeline run not found"
    r = await pipeline_client.get("/api/v1/pipeline/runs/not-a-uuid", headers=h)
    assert r.status_code == 404 and r.json()["detail"] == "Pipeline run not found"
    r = await pipeline_client.get(f"/api/v1/pipeline/runs/{uuid4()}/nodes/extract", headers=h)
    assert r.status_code == 404 and r.json()["detail"] == "Pipeline run not found"


@pytest.mark.asyncio
async def test_notification_unread_toggle_and_errors(notifications_client, db_session):
    user, org = await notif._seed_principal(db_session)
    token = create_app_access_token(
        subject=str(user.id), organization_id=str(org.id), email=user.email
    )
    h = notif._headers(token=token, organization_id=str(org.id))
    n = await notif._seed_notification(db_session, user=user, org=org, is_read=True)

    unread = await notifications_client.patch(f"/api/v1/notifications/{n.id}/unread", headers=h)
    assert unread.status_code == 200
    assert unread.json() == {"notification_id": str(n.id), "is_read": False}
    count = await notifications_client.get("/api/v1/notifications/unread-count", headers=h)
    assert count.json()["unread_count"] == 1

    bad = await notifications_client.patch("/api/v1/notifications/not-a-uuid/unread", headers=h)
    assert bad.status_code == 422
    assert bad.json()["detail"] == "Invalid notification_id format"
    missing = await notifications_client.patch(f"/api/v1/notifications/{uuid4()}/unread", headers=h)
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Notification not found"


@pytest.mark.asyncio
async def test_notifications_are_private_to_their_owner(notifications_client, db_session):
    owner, org = await notif._seed_principal(db_session)
    n = await notif._seed_notification(db_session, user=owner, org=org, is_read=True)
    other, other_org = await notif._seed_principal(db_session)
    token = create_app_access_token(
        subject=str(other.id), organization_id=str(other_org.id), email=other.email
    )
    h = notif._headers(token=token, organization_id=str(other_org.id))
    r = await notifications_client.patch(f"/api/v1/notifications/{n.id}/unread", headers=h)
    assert r.status_code == 404
