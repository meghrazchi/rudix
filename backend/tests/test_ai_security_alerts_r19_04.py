"""Notifications, email, realtime, and webhooks of a new issue (1.9.0, R19-04)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate, issue_alerts
from app.application.realtime.publisher import PENDING_INFO_KEY
from app.core.config import settings
from app.core.egress_guard import EgressBlockedError
from app.domains.webhooks.services import event_delivery
from app.models.ai_security import AiSecurityIssue
from app.models.notification import Notification
from app.models.organization_member import OrganizationMember
from app.models.outbox import OutboxMessage
from app.models.webhook import Webhook, WebhookDelivery
from app.workers import email_tasks, webhook_tasks
from tests.ai_security_support import factory_of, make_org


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    gate.forget_all()
    yield
    gate.forget_all()


async def _issue(session: AsyncSession, org_id: UUID, **values: Any) -> AiSecurityIssue:
    fields: dict[str, Any] = {
        "organization_id": org_id,
        "policy_version": 1,
        "detector": "broad_sharing",
        "threat_type": "broad_sharing",
        "severity": "high",
        "status": "open",
        "correlation_key": f"session:{uuid4()}",
        "title": "Sensitive content shared with a broad audience",
        "first_seen_at": datetime.now(UTC),
        "last_seen_at": datetime.now(UTC),
        "last_event_sequence": 1,
    }
    issue = AiSecurityIssue(**{**fields, **values})
    session.add(issue)
    await session.flush()
    return issue


async def _people(session: AsyncSession, *roles: str) -> Any:
    org, user = await make_org(session)
    others = [user]
    for role in roles:
        _, person = await make_org(session)
        session.add(OrganizationMember(organization_id=org.id, user_id=person.id, role=role))
        others.append(person)
    await session.flush()
    return org, others


async def _all(session: AsyncSession, model: Any) -> list[Any]:
    return list((await session.execute(select(model))).scalars().all())


async def test_reviewers_are_told_once_per_hour_by_email(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "email_enabled", True)
    monkeypatch.setattr(settings, "realtime_events_enabled", True)
    org, people = await _people(db_session, "owner", "security_admin", "member", "admin")
    people[4].is_active = False
    first = await _issue(db_session, org.id, actor_user_id=people[3].id)
    await issue_alerts.announce_issue(db_session, first, action="record")
    await issue_alerts.announce_issue(db_session, await _issue(db_session, org.id), action="record")
    notified = await _all(db_session, Notification)
    assert {row.user_id for row in notified} == {people[1].id, people[2].id}
    assert len(notified) == 4 and notified[0].source_id == str(first.id)
    assert notified[0].href == f"/protect/issues/{first.id}"
    emails = await _all(db_session, OutboxMessage)
    assert {row.task_name for row in emails} == {email_tasks.send_transactional_email.name}
    assert len(emails) == 2
    text = str([row.kwargs for row in emails]) + str([(r.title, r.message) for r in notified])
    assert str(people[3].id) not in text and (people[3].display_name or "") not in text
    pending = db_session.sync_session.info[PENDING_INFO_KEY]
    changes = [item for item in pending if item.type == "ai_security.issue"]
    assert changes[0].payload == {"issue_id": str(first.id), "status": "open"}
    assert set(changes[0].audience.roles) == {"owner", "admin", "security_admin"}


@pytest.mark.parametrize(
    ("severity", "action", "expected"),
    [("medium", "record", 0), ("medium", "alert", 1), ("critical", "record", 1)],
)
async def test_when_to_notify(
    db_session: AsyncSession, severity: str, action: str, expected: int
) -> None:
    org, _ = await _people(db_session, "owner")
    issue = await _issue(db_session, org.id, severity=severity)
    await issue_alerts.announce_issue(db_session, issue, action=action)
    assert len(await _all(db_session, Notification)) == expected
    assert await _all(db_session, OutboxMessage) == []  # email is off


# --- webhooks ---------------------------------------------------------------------------


async def _hook(session: AsyncSession, org_id: UUID, **values: Any) -> Webhook:
    fields: dict[str, Any] = {
        "organization_id": org_id,
        "name": "Hook",
        "url": "https://hooks.example.com/x",
        "secret_prefix": "whsec_testprefix",
        "secret_hash": "a" * 64,
        "event_types": [issue_alerts.WEBHOOK_EVENT],
        "status": "active",
        "retry_policy": {"max_attempts": 2, "backoff_seconds": 30},
    }
    hook = Webhook(**{**fields, **values})
    session.add(hook)
    await session.flush()
    return hook


async def _delivery(session: AsyncSession, **values: Any) -> tuple[UUID, WebhookDelivery]:
    org, _ = await make_org(session)
    await _hook(session, org.id, **values)
    issue = await _issue(session, org.id)
    await issue_alerts.announce_issue(session, issue, action="record")
    (delivery,) = await _all(session, WebhookDelivery)
    await session.commit()
    return org.id, delivery


def _answers(monkeypatch: pytest.MonkeyPatch, *results: Any) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    queue = list(results)

    async def post(url: str, **kwargs: Any) -> Any:
        calls.append({"url": url, **kwargs})
        result = queue.pop(0)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(status_code=result)

    monkeypatch.setattr(event_delivery, "guarded_post", post)
    return calls


@pytest.mark.isolation
async def test_only_subscribed_active_webhooks_of_the_organization(
    db_session: AsyncSession,
) -> None:
    org, _ = await make_org(db_session)
    other, _ = await make_org(db_session)
    wanted = await _hook(db_session, org.id)
    await _hook(db_session, org.id, event_types=["document.indexed"])
    await _hook(db_session, org.id, status="disabled")
    await _hook(db_session, other.id)
    issue = await _issue(db_session, org.id)
    await issue_alerts.announce_issue(db_session, issue, action="record")
    (delivery,) = await _all(db_session, WebhookDelivery)
    assert delivery.webhook_id == wanted.id
    assert set(delivery.payload["data"]) == {
        "issue_id",
        "detector",
        "threat_type",
        "severity",
        "opened_at",
    }
    with pytest.raises(ValueError, match="unknown webhook event"):
        await event_delivery.enqueue_webhook_event(
            db_session, organization_id=org.id, event_type="nope", source_id=uuid4(), data={}
        )


async def test_other_subscriptions_do_not_hide_a_webhook(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(event_delivery, "MAX_WEBHOOKS", 2)
    org, _ = await make_org(db_session)
    for _ in range(3):
        await _hook(db_session, org.id, event_types=["document.indexed"])
    wanted = {(await _hook(db_session, org.id)).id for _ in range(2)}
    issue = await _issue(db_session, org.id)
    await issue_alerts.announce_issue(db_session, issue, action="record")
    assert {item.webhook_id for item in await _all(db_session, WebhookDelivery)} == wanted
    # More subscribers than the limit: the oldest get the event, and the log says so.
    await _hook(db_session, org.id)
    warnings: list[str] = []
    monkeypatch.setattr(event_delivery._logger, "warning", lambda name, **_: warnings.append(name))
    count = await event_delivery.enqueue_webhook_event(
        db_session,
        organization_id=org.id,
        event_type=issue_alerts.WEBHOOK_EVENT,
        source_id=issue.id,
        data={},
    )
    assert count == 2 and warnings == ["webhooks.event_subscribers_capped"]


async def test_a_delivery_is_posted_once_per_attempt(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, delivery = await _delivery(db_session)
    calls = _answers(monkeypatch, 500, 204)
    factory = factory_of(db_session)

    async def attempt(number: int, organization_id: UUID = org_id) -> str:
        return await event_delivery.deliver_event(
            organization_id, delivery.id, number, session_factory=factory
        )

    assert await attempt(1, uuid4()) == "skipped"  # another organization
    assert await attempt(1) == "pending"
    assert await attempt(1) == "skipped"  # redelivered
    await db_session.refresh(delivery)
    assert (delivery.attempt_count, delivery.http_status_code) == (1, 500)
    assert delivery.next_retry_at is not None
    await db_session.commit()
    assert await attempt(2) == "delivered"
    assert len(calls) == 2 and calls[0]["target"] == "webhook"
    assert calls[0]["headers"]["X-Rudix-Delivery-ID"] == str(delivery.id)
    dispatches = [row.kwargs["attempt"] for row in await _all(db_session, OutboxMessage)]
    assert sorted(dispatches) == [1, 2]


@pytest.mark.parametrize(
    ("result", "error"),
    [
        (
            EgressBlockedError("address", "The URL must point to a public host."),
            "Delivery blocked",
        ),
        (httpx.ReadTimeout("secret"), "Request timed out"),
        (RuntimeError("secret"), "Delivery error: RuntimeError"),
    ],
)
async def test_failures_are_recorded_safely(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, result: Exception, error: str
) -> None:
    org_id, delivery = await _delivery(db_session, retry_policy={})
    _answers(monkeypatch, result)
    outcome = await event_delivery.deliver_event(
        org_id, delivery.id, 1, session_factory=factory_of(db_session)
    )
    await db_session.refresh(delivery)
    assert outcome == delivery.status == "failed"
    assert delivery.error_message.startswith(error) and "secret" not in delivery.error_message


async def test_a_delivery_taken_by_another_worker_meanwhile(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_id, delivery = await _delivery(db_session)

    async def post(*_: Any, **__: Any) -> Any:
        delivery.attempt_count = 1
        await db_session.commit()
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(event_delivery, "guarded_post", post)
    assert (
        await event_delivery.deliver_event(
            org_id, delivery.id, 1, session_factory=factory_of(db_session)
        )
        == "skipped"
    )


def test_retry_limits() -> None:
    assert event_delivery._limits(None) == (1, 60)
    assert event_delivery._limits({"max_attempts": 99, "backoff_seconds": 10**6}) == (5, 3600)


def test_the_task(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(webhook_tasks, "run_async", lambda value: value)
    monkeypatch.setattr(webhook_tasks, "deliver_event", lambda *args: args)
    org, delivery = uuid4(), uuid4()
    result = webhook_tasks.deliver_webhook_event.run(
        organization_id=str(org), delivery_id=str(delivery), attempt=2
    )
    assert result == (org, delivery, 2)
