"""Coverage round 2: webhook update, bot installation constraint errors, A/B number coercion."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ab_testing.services.ab_testing_service import _float
from app.domains.bots.repositories.bots import BotRepository
from app.domains.webhooks.repositories.webhooks import WebhooksRepository
from app.models.organization import Organization

pytestmark = pytest.mark.asyncio


async def _org(db: AsyncSession) -> Organization:
    org = Organization(name="Misc", slug=f"misc-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def test_webhook_update_changes_only_supplied_fields(db_session: AsyncSession) -> None:
    repo = WebhooksRepository()
    org = await _org(db_session)
    webhook = await repo.create_webhook(
        db_session,
        organization_id=org.id,
        name="hook",
        description=None,
        url="https://example.com/a",
        secret_prefix="whsec_a",
        secret_hash="hash-a",
        event_types=["document.indexed"],
        retry_policy={"max_attempts": 3},
        created_by_id=None,
    )

    untouched = await repo.update_webhook(
        db_session,
        webhook=webhook,
        name=None,
        description=None,
        url=None,
        event_types=None,
        status=None,
        retry_policy=None,
    )
    assert (untouched.name, untouched.url, untouched.status) == (
        "hook",
        "https://example.com/a",
        "active",
    )

    updated = await repo.update_webhook(
        db_session,
        webhook=webhook,
        name="renamed",
        description="Notifies on indexing",
        url="https://example.com/b",
        event_types=["document.indexed", "document.failed"],
        status="paused",
        retry_policy={"max_attempts": 5},
        secret_prefix="whsec_b",
        secret_hash="hash-b",
    )
    assert updated.description == "Notifies on indexing"
    assert updated.url == "https://example.com/b"
    assert updated.event_types == ["document.indexed", "document.failed"]
    assert (updated.status, updated.retry_policy) == ("paused", {"max_attempts": 5})
    assert (updated.secret_prefix, updated.secret_hash) == ("whsec_b", "hash-b")
    other = await _org(db_session)
    assert (
        await repo.get_webhook(db_session, webhook_id=webhook.id, organization_id=other.id) is None
    )


async def test_bot_installation_non_scope_integrity_errors_are_not_masked(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    with pytest.raises(IntegrityError):
        await BotRepository().create_installation(
            db_session,
            organization_id=org.id,
            provider="slack",
            external_workspace_id="T-bad",
            external_tenant_id="",
            external_team_id="",
            display_name="Bot",
            status="definitely-not-a-status",
            default_source_scope={},
            config={},
            installed_by_user_id=None,
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, None), (True, None), (3, 3.0), (0.25, 0.25), ("0.5", None), ([1], None)],
)
async def test_ab_float_coercion_only_accepts_real_numbers(
    value: object, expected: float | None
) -> None:
    assert _float({"score": value}, "score") == expected
    assert _float({}, "score") is None
