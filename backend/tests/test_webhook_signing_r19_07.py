# ruff: noqa: I001
"""Signed webhook deliveries and webhooks that carry content (1.9.0, R19-07)."""

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)

import hashlib
import hmac
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, outbound_guard
from app.application.ai_security.outbound_guard import BLOCKED, UNCHECKED
from app.core.config import settings
from app.domains.webhooks.services import event_delivery, signing
from app.interfaces.http import admin_webhooks
from app.models.outbox import OutboxMessage
from app.models.webhook import Webhook, WebhookDelivery
from tests import test_security_review_c1_egress as webhooks
from tests.ai_outbound_support import SSN, add_policy, guard_audit
from tests.ai_security_support import factory_of, make_org, queued_events
from tests.test_model_credential_cipher import _load_script

admin_client = webhooks.admin_client
URL = "/api/v1/admin/webhooks"
NEW = {"name": "Hook", "url": "https://hooks.example.com/x", "event_types": []}


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    gate.forget_all()
    yield
    gate.forget_all()


@pytest.fixture
def key_ring(monkeypatch: pytest.MonkeyPatch) -> str:
    key = Fernet.generate_key().decode()
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(f"k1:{key}"))
    return key


@pytest.fixture
def posts(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def post(url: str, **kwargs: Any) -> Any:
        calls.append({"url": url, **kwargs})
        return SimpleNamespace(status_code=204, text="")

    monkeypatch.setattr(event_delivery, "guarded_post", post)
    monkeypatch.setattr(admin_webhooks, "guarded_post", post)
    return calls


def _valid(call: dict[str, Any], secret: str) -> bool:
    """What a receiver computes."""
    headers = call["headers"]
    message = headers["X-Rudix-Timestamp"].encode() + b"." + call["content"]
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return bool(headers.get("X-Rudix-Signature-256") == f"sha256={expected}")


async def test_new_and_rotated_webhooks_are_signed(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    key_ring: str,
    posts: list[dict[str, Any]],
) -> None:
    _, headers = await webhooks._seed_admin(db_session)
    created = (await admin_client.post(URL, json=NEW, headers=headers)).json()
    assert created["is_signed"] is True
    secret, url = created["raw_secret"], f"{URL}/{created['id']}"
    assert (await admin_client.post(f"{url}/test", headers=headers)).status_code == 200
    assert _valid(posts[0], secret)
    rotated = (await admin_client.post(f"{url}/rotate-secret", headers=headers)).json()
    assert rotated["is_signed"] is True and rotated["raw_secret"] != secret
    await admin_client.post(f"{url}/test", headers=headers)
    assert _valid(posts[1], rotated["raw_secret"]) and not _valid(posts[1], secret)
    (row,) = (await db_session.execute(select(Webhook))).scalars().all()
    stored = str([getattr(row, column.key) for column in Webhook.__table__.columns])
    assert rotated["raw_secret"] not in stored
    shown = (await admin_client.get(url, headers=headers)).text
    assert "encrypted_secret" not in shown and str(row.encrypted_secret) not in shown


async def test_without_a_key_ring_a_webhook_stays_unsigned(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    posts: list[dict[str, Any]],
) -> None:
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    _, headers = await webhooks._seed_admin(db_session)
    created = (await admin_client.post(URL, json=NEW, headers=headers)).json()
    assert created["is_signed"] is False
    await admin_client.post(f"{URL}/{created['id']}/test", headers=headers)
    assert "X-Rudix-Signature-256" not in posts[0]["headers"]
    # Rotating once a key ring exists signs it.
    ring = SecretStr(f"k1:{Fernet.generate_key().decode()}")
    monkeypatch.setattr(settings, "model_credential_encryption_keys", ring)
    rotated = await admin_client.post(f"{URL}/{created['id']}/rotate-secret", headers=headers)
    assert rotated.json()["is_signed"] is True


async def test_a_signed_webhook_is_never_sent_unsigned(
    admin_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    key_ring: str,
    posts: list[dict[str, Any]],
) -> None:
    _, headers = await webhooks._seed_admin(db_session)
    created = (await admin_client.post(URL, json=NEW, headers=headers)).json()
    other = SecretStr(f"k2:{Fernet.generate_key().decode()}")
    monkeypatch.setattr(settings, "model_credential_encryption_keys", other)
    tested = await admin_client.post(f"{URL}/{created['id']}/test", headers=headers)
    (item,) = tested.json()["items"]
    assert posts == [] and item["status"] == "failed"
    assert item["error_message"] == signing.SIGNING_FAILED


# --- event deliveries -------------------------------------------------------------------


async def _delivery(
    session: AsyncSession, data: dict[str, Any], secret: str | None = None
) -> tuple[UUID, WebhookDelivery]:
    org, _ = await make_org(session)
    hook = Webhook(
        organization_id=org.id,
        name="Hook",
        url="https://hooks.example.com/x",
        secret_prefix="whsec_test",
        secret_hash="a" * 64,
        event_types=["feedback.created"],
        status="active",
        retry_policy={"max_attempts": 2, "backoff_seconds": 30},
    )
    if secret is not None:
        signing.store_secret(hook, await signing.protect_secret(secret))
    session.add(hook)
    await session.flush()
    await event_delivery.enqueue_webhook_event(
        session,
        organization_id=org.id,
        event_type="feedback.created",
        source_id=uuid4(),
        data=data,
    )
    await session.commit()
    (delivery,) = (await session.execute(select(WebhookDelivery))).scalars().all()
    return org.id, delivery


async def _deliver(session: AsyncSession, org_id: UUID, delivery: Any, attempt: int = 1) -> str:
    outcome = await event_delivery.deliver_event(
        org_id, delivery.id, attempt, session_factory=factory_of(session)
    )
    await session.refresh(delivery)
    return outcome


async def test_events_are_signed(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    key_ring: str,
    posts: list[dict[str, Any]],
) -> None:
    org_id, delivery = await _delivery(db_session, {"severity": "high"}, "whsec_mine")
    assert await _deliver(db_session, org_id, delivery) == "delivered"
    assert _valid(posts[0], "whsec_mine")
    assert posts[0]["headers"]["X-Rudix-Delivery-ID"] == str(delivery.id)


async def test_an_event_with_an_unreadable_secret_is_retried_and_never_sent(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    key_ring: str,
    posts: list[dict[str, Any]],
) -> None:
    org_id, delivery = await _delivery(db_session, {}, "whsec_mine")
    monkeypatch.setattr(settings, "model_credential_encryption_keys", None)
    assert await _deliver(db_session, org_id, delivery) == "pending"
    assert await _deliver(db_session, org_id, delivery, 2) == "failed"
    assert posts == [] and delivery.error_message == signing.SIGNING_FAILED


@pytest.fixture
def guard_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)


async def test_an_event_with_content_is_checked(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    guard_on: None,
    posts: list[dict[str, Any]],
) -> None:
    org_id, delivery = await _delivery(db_session, {"comment": f"My number is {SSN}"})
    await add_policy(db_session, org_id)
    assert await _deliver(db_session, org_id, delivery) == "failed"  # no second attempt
    assert posts == [] and delivery.error_message == BLOCKED
    (event,) = await queued_events(db_session, org_id)
    assert (event.kind, event.outcome, event.output_finding_count) == ("send", "denied", 1)
    assert len(await guard_audit(db_session, org_id)) == 1


async def test_an_event_that_could_not_be_checked_is_tried_again(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    guard_on: None,
    posts: list[dict[str, Any]],
) -> None:
    async def broken(*_: Any, **__: Any) -> Any:
        raise RuntimeError("down")

    org_id, delivery = await _delivery(db_session, {"comment": "Two words"})
    await add_policy(db_session, org_id)
    with monkeypatch.context() as patch:
        patch.setattr(outbound_guard, "load_plan", broken)
        assert await _deliver(db_session, org_id, delivery) == "pending"
    assert posts == [] and delivery.error_message == UNCHECKED
    assert await queued_events(db_session, org_id) == []
    assert await _deliver(db_session, org_id, delivery, 2) == "delivered"
    assert len(posts) == 1
    (event,) = await queued_events(db_session, org_id)
    assert (event.outcome, event.output_finding_count) == ("succeeded", 0)
    tasks = (await db_session.execute(select(OutboxMessage.task_name))).scalars().all()
    assert tasks.count(event_delivery.DELIVER_TASK) == 2


async def test_an_event_of_ids_is_not_checked(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    guard_on: None,
    posts: list[dict[str, Any]],
) -> None:
    async def never(*_: Any, **__: Any) -> Any:
        raise AssertionError("checked")

    monkeypatch.setattr(outbound_guard, "load_plan", never)
    org_id, delivery = await _delivery(db_session, {"issue_id": str(uuid4()), "severity": "high"})
    assert await _deliver(db_session, org_id, delivery) == "delivered"


# --- key rotation -----------------------------------------------------------------------


async def test_the_rotation_script_covers_webhooks(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, key_ring: str
) -> None:
    await _delivery(db_session, {}, "whsec_mine")
    await _delivery_free(db_session)
    script = _load_script()
    new = f"k2:{Fernet.generate_key().decode()},k1:{key_ring}"
    monkeypatch.setattr(settings, "model_credential_encryption_keys", SecretStr(new))
    out: list[str] = []
    code = await script.run(
        SimpleNamespace(batch_size=10),
        loader=script.load_webhooks,
        session_factory=factory_of(db_session),
        out=out.append,
    )
    assert code == 0 and out[0] == "rotated=1 skipped=0 failed=0 remaining=0"
    rows = await db_session.execute(select(Webhook).execution_options(populate_existing=True))
    secrets = {row.encryption_key_id: signing.signing_secret(row) for row in rows.scalars()}
    assert secrets == {"k2": "whsec_mine", None: None}


async def _delivery_free(session: AsyncSession) -> None:
    org, _ = await make_org(session)
    session.add(
        Webhook(
            organization_id=org.id,
            name="Old",
            url="https://hooks.example.com/y",
            secret_prefix="whsec_old",
            secret_hash="b" * 64,
            event_types=[],
            status="active",
            retry_policy={},
        )
    )
    await session.commit()
