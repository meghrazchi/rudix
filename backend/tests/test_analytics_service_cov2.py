from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.analytics.schemas.analytics import AnalyticsEventIngestRequest
from app.domains.analytics.services import analytics_service as svc_module
from app.domains.analytics.services.analytics_service import AnalyticsService
from app.models.organization import Organization
from app.models.usage import UsageEvent

service = AnalyticsService()


async def seed_org(db: AsyncSession, *, analytics_enabled: bool = True) -> Organization:
    org = Organization(name="An", slug=f"an-{uuid4().hex}", analytics_enabled=analytics_enabled)
    db.add(org)
    await db.flush()
    return org


def event(name: str = "feature.chat.viewed", **kw: object) -> AnalyticsEventIngestRequest:
    return AnalyticsEventIngestRequest(event_name=name, surface="app", **kw)  # type: ignore[arg-type]


async def event_count(db: AsyncSession, org: Organization) -> int:
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(UsageEvent)
                .where(UsageEvent.organization_id == org.id)
            )
        ).scalar_one()
    )


def test_range_bounds_validate_order_and_default_to_thirty_days() -> None:
    with pytest.raises(ValueError, match="from must be less than or equal to to"):
        svc_module._range_bounds(date(2026, 2, 2), date(2026, 2, 1))
    start, end = svc_module._range_bounds(None, date(2026, 3, 30))
    assert (end - start).days == 29
    assert svc_module._range_bounds(date(2026, 1, 1), date(2026, 1, 1)) == (
        date(2026, 1, 1),
        date(2026, 1, 1),
    )


@pytest.mark.asyncio
async def test_policy_reasons(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    org = await seed_org(db_session)
    off_org = await seed_org(db_session, analytics_enabled=False)
    monkeypatch.setattr(settings, "feature_enable_product_analytics", True)
    assert (await service.resolve_policy(db_session, organization_id=org.id)).enabled is True
    unknown = await service.resolve_policy(db_session, organization_id=uuid4())
    assert (unknown.enabled, unknown.disabled_reason) == (False, "organization_not_found")
    opted_out = await service.resolve_policy(db_session, organization_id=off_org.id)
    assert opted_out.disabled_reason == "disabled_by_organization"
    monkeypatch.setattr(settings, "feature_enable_product_analytics", False)
    env_off = await service.resolve_policy(db_session, organization_id=org.id)
    assert env_off.disabled_reason == "disabled_by_environment"


@pytest.mark.asyncio
async def test_record_event_respects_policy_and_deduplicates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_product_analytics", True)
    org = await seed_org(db_session)
    off_org = await seed_org(db_session, analytics_enabled=False)
    user_id = uuid4()

    async def record(
        organization: Organization, request: AnalyticsEventIngestRequest
    ) -> tuple[bool, bool]:
        return await service.record_event(
            db_session, organization_id=organization.id, user_id=user_id, request=request
        )

    assert await record(off_org, event()) == (False, False)
    assert await event_count(db_session, off_org) == 0

    assert await record(org, event()) == (True, False)
    # Without a dedupe key repeated events are all stored.
    assert await record(org, event()) == (True, False)
    assert await event_count(db_session, org) == 2

    # Activation events are recorded once per user.
    assert await record(org, event("activation.first_upload")) == (True, False)
    assert await record(org, event("activation.first_upload")) == (True, True)
    assert await event_count(db_session, org) == 3

    # Other events deduplicate on their key.
    keyed = event("feature.chat.question_submitted", dedupe_key="q-1")
    assert await record(org, keyed) == (True, False)
    assert await record(org, keyed) == (True, True)
    other_key = event("feature.chat.question_submitted", dedupe_key="q-2")
    assert await record(org, other_key) == (True, False)
    assert await event_count(db_session, org) == 5


@pytest.mark.xfail(
    strict=True,
    reason="analytics_service.py L120/L132-139: the lookup strips dedupe_key but the stored "
    "metadata keeps the raw value, so a key with surrounding whitespace never deduplicates",
)
@pytest.mark.asyncio
async def test_dedupe_key_with_whitespace_still_deduplicates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_product_analytics", True)
    org = await seed_org(db_session)
    request = event("feature.chat.question_submitted", dedupe_key="  q-9 ")
    user_id = uuid4()
    first = await service.record_event(
        db_session, organization_id=org.id, user_id=user_id, request=request
    )
    second = await service.record_event(
        db_session, organization_id=org.id, user_id=user_id, request=request
    )
    assert first == (True, False)
    assert second == (True, True)
