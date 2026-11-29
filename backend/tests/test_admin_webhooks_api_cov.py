"""Extra HTTP coverage for /admin/webhooks: test ping, deliveries paging, error paths."""

from __future__ import annotations

from typing import ClassVar
from uuid import uuid4

import httpx
import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.auth.token_codec import create_app_access_token
from app.core.egress_guard import EgressBlockedError
from app.domains.webhooks.repositories.webhooks import WebhooksRepository
from app.interfaces.http import admin_webhooks
from app.models.enums import OrganizationRole
from tests import test_admin_webhooks_api as base

admin_client = base.admin_client
BASE = "/api/v1/admin/webhooks"


async def _admin(db):
    user, org = await base._seed_principal(db, role=OrganizationRole.admin)
    token = create_app_access_token(
        user_id=str(user.id), organization_id=str(org.id), role=OrganizationRole.admin.value
    )
    return user, org, base._auth_headers(token=token, organization_id=str(org.id))


class _FakeGuardedPost:
    """Stand-in for the egress-guarded POST used by the webhook test-ping endpoint."""

    behaviour: ClassVar[object] = httpx.Response(200, text="ok")
    calls: ClassVar[list[dict]] = []

    @classmethod
    async def post(
        cls,
        url: str,
        *,
        target: str,
        timeout: float,
        content: bytes | None = None,
        headers: dict | None = None,
        **_: object,
    ) -> httpx.Response:
        cls.calls.append({"url": url, "target": target, "content": content, "headers": headers})
        outcome = cls.behaviour
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, httpx.Response)
        return outcome


@pytest.fixture
def fake_http(monkeypatch):
    _FakeGuardedPost.calls = []
    _FakeGuardedPost.behaviour = httpx.Response(200, text="ok")
    monkeypatch.setattr(admin_webhooks, "guarded_post", _FakeGuardedPost.post)
    return _FakeGuardedPost


@pytest.mark.asyncio
async def test_webhook_test_ping_outcomes(admin_client, db_session, fake_http):
    _, org, headers = await _admin(db_session)
    webhook = await base._seed_webhook(
        db_session, organization_id=org.id, url="https://example.com/h"
    )
    url = f"{BASE}/{webhook.id}/test"

    ok = await admin_client.post(url, headers=headers)
    assert ok.status_code == 200, ok.text
    item = ok.json()["items"][0]
    assert item["status"] == "delivered"
    assert item["http_status_code"] == 200
    assert item["event_type"] == "webhook.test"
    sent = fake_http.calls[-1]
    assert sent["url"] == "https://example.com/h"
    assert sent["target"] == "webhook"
    assert sent["headers"]["X-Rudix-Event"] == "webhook.test"
    assert sent["headers"]["X-Rudix-Webhook-ID"] == str(webhook.id)
    assert b'"event":"webhook.test"' in sent["content"]

    fake_http.behaviour = httpx.Response(500, text="boom")
    failed = await admin_client.post(url, headers=headers)
    assert failed.json()["items"][0]["status"] == "failed"
    assert failed.json()["items"][0]["http_status_code"] == 500

    fake_http.behaviour = httpx.ReadTimeout("slow")
    timeout = await admin_client.post(url, headers=headers)
    assert timeout.json()["items"][0]["status"] == "failed"
    assert timeout.json()["items"][0]["error_message"] == "Request timed out"

    fake_http.behaviour = RuntimeError("secret internals")
    broken = await admin_client.post(url, headers=headers)
    msg = broken.json()["items"][0]["error_message"]
    assert msg == "Delivery error: RuntimeError"
    assert "secret internals" not in broken.text

    # The egress guard refusing the receiver address is recorded as a failed delivery.
    fake_http.behaviour = EgressBlockedError("address", "Target address is not allowed")
    blocked = await admin_client.post(url, headers=headers)
    blocked_item = blocked.json()["items"][0]
    assert blocked_item["status"] == "failed"
    assert blocked_item["http_status_code"] is None
    assert blocked_item["error_message"] == "Delivery blocked: Target address is not allowed"

    history = await admin_client.get(f"{BASE}/{webhook.id}/deliveries", headers=headers)
    assert history.status_code == 200
    assert len(history.json()["items"]) == 5


@pytest.mark.asyncio
async def test_webhook_test_ping_disabled_and_missing(admin_client, db_session, fake_http):
    _, org, headers = await _admin(db_session)
    disabled = await base._seed_webhook(db_session, organization_id=org.id, status="disabled")

    r = await admin_client.post(f"{BASE}/{disabled.id}/test", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "Cannot test a disabled webhook"
    assert fake_http.calls == []

    for path in (f"{BASE}/{uuid4()}/test", f"{BASE}/not-a-uuid/test"):
        r = await admin_client.post(path, headers=headers)
        assert r.status_code == 404 and r.json()["detail"] == "Webhook not found"


@pytest.mark.asyncio
async def test_not_found_paths_for_invalid_and_unknown_ids(admin_client, db_session):
    _, _, headers = await _admin(db_session)
    for bad in ("not-a-uuid", str(uuid4())):
        for method, path, body in [
            ("get", f"{BASE}/{bad}", None),
            ("patch", f"{BASE}/{bad}", {"name": "x"}),
            ("delete", f"{BASE}/{bad}", None),
            ("post", f"{BASE}/{bad}/rotate-secret", None),
            ("get", f"{BASE}/{bad}/deliveries", None),
        ]:
            kwargs = {"headers": headers}
            if body is not None:
                kwargs["json"] = body
            r = await getattr(admin_client, method)(path, **kwargs)
            assert r.status_code == 404, (method, path)
            assert r.json()["detail"] == "Webhook not found"


@pytest.mark.asyncio
async def test_rotate_secret_changes_prefix_and_is_org_scoped(admin_client, db_session):
    _, org, headers = await _admin(db_session)
    webhook = await base._seed_webhook(db_session, organization_id=org.id)
    before = webhook.secret_prefix

    rotated = await admin_client.post(f"{BASE}/{webhook.id}/rotate-secret", headers=headers)
    assert rotated.status_code == 200, rotated.text
    data = rotated.json()
    assert data["raw_secret"].startswith("whsec_")
    assert data["secret_prefix"] != before

    # the listing never returns the raw secret again
    got = await admin_client.get(f"{BASE}/{webhook.id}", headers=headers)
    assert "raw_secret" not in got.json()

    _, _other_org, other_headers = await _admin(db_session)
    foreign = await admin_client.post(f"{BASE}/{webhook.id}/rotate-secret", headers=other_headers)
    assert foreign.status_code == 404
    foreign_test = await admin_client.post(f"{BASE}/{webhook.id}/test", headers=other_headers)
    assert foreign_test.status_code == 404
    foreign_list = await admin_client.get(f"{BASE}/{webhook.id}/deliveries", headers=other_headers)
    assert foreign_list.status_code == 404


@pytest.mark.asyncio
async def test_deliveries_pagination_with_cursor(admin_client, db_session):
    _, org, headers = await _admin(db_session)
    webhook = await base._seed_webhook(db_session, organization_id=org.id)
    repo = WebhooksRepository()
    for i in range(3):
        await repo.create_delivery(
            db_session,
            webhook_id=webhook.id,
            organization_id=org.id,
            event_type="document.indexed",
            payload={"n": i},
        )
    await db_session.commit()

    first = await admin_client.get(
        f"{BASE}/{webhook.id}/deliveries", headers=headers, params={"limit": 2}
    )
    assert first.status_code == 200, first.text
    assert len(first.json()["items"]) == 2
    cursor = first.json()["next_cursor"]
    assert cursor

    second = await admin_client.get(
        f"{BASE}/{webhook.id}/deliveries", headers=headers, params={"limit": 2, "cursor": cursor}
    )
    assert second.status_code == 200
    assert len(second.json()["items"]) == 1
    assert second.json()["next_cursor"] is None
    seen = {i["id"] for i in first.json()["items"] + second.json()["items"]}
    assert len(seen) == 3
