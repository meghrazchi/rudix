"""Billing webhooks on PostgreSQL (0.9.0, B1, R09-03): the tenant is bound under strict RLS
before tenant writes, and concurrent duplicate deliveries apply once."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import RlsEnforcement, settings
from app.core.metrics import registry
from app.db.session import get_db_session
from app.domains.billing.providers.stripe.adapter import normalize_event
from app.domains.billing.repositories.billing import BillingRepository
from app.domains.billing.services import billing_events
from app.main import app
from app.models.billing import BillingInvoice, BillingWebhookEvent
from app.models.organization import Organization
from tests.billing_support import (
    TEAM_LIMITS,
    FakeStripe,
    fake_stripe,  # noqa: F401
    make_event,
    seed_org_user,
    seed_plans,
    signed,
    stripe_invoice,
    stripe_subscription,
)
from tests.conftest import RLS_PROBE_ROLE, RlsProbe

pytestmark = pytest.mark.requires_postgres

URL = "/api/v1/billing/webhooks/stripe"
T1 = 1_767_225_600


@pytest_asyncio.fixture
async def probe_client(
    monkeypatch: pytest.MonkeyPatch, rls_probe_session: RlsProbe
) -> AsyncIterator[AsyncClient]:
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    monkeypatch.setattr(settings, "rls_enforcement", RlsEnforcement.strict)
    session = rls_probe_session.session

    async def _override() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_db_session] = _override
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    app.dependency_overrides.clear()


async def _post(client: AsyncClient, event: dict[str, Any]) -> Any:
    body, headers = signed(event)
    return await client.post(URL, content=body, headers=headers)


def _bindings() -> float:
    value = registry.get_sample_value(
        "rudix_rls_resolved_tenant_bindings_total", {"path": "billing_webhook"}
    )
    return float(value or 0.0)


@pytest.mark.asyncio
async def test_webhook_binds_tenant_under_strict_rls(
    probe_client: AsyncClient,
    rls_probe_session: RlsProbe,
    fake_stripe: FakeStripe,  # noqa: F811
) -> None:
    session = rls_probe_session.session
    await seed_plans(session)
    org, _ = await seed_org_user(session)
    org_id = org.id
    await BillingRepository().add_customer(
        session, organization_id=org_id, provider="stripe", customer_id="cus_PfakeCustomer"
    )
    await session.execute(
        text(f"GRANT UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await session.execute(
        text(f"GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await rls_probe_session.become_probe(organization_id=None, mode="strict")
    await session.commit()
    before = _bindings()

    created = make_event("customer.subscription.created", stripe_subscription(org_id), created=T1)
    response = await _post(probe_client, created)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "processed"
    paid = make_event("invoice.paid", stripe_invoice(org_id), created=T1 + 60)
    assert (await _post(probe_client, paid)).json()["status"] == "processed"
    current = (await session.execute(text("SELECT current_user"))).scalar_one()
    assert current == RLS_PROBE_ROLE
    assert _bindings() == before + 2

    await rls_probe_session.become_owner()
    invoices = (
        (
            await session.execute(
                text(
                    "SELECT organization_id FROM billing_invoices "
                    "WHERE provider_invoice_id = 'in_PfakeInvoice'"
                )
            )
        )
        .scalars()
        .all()
    )
    assert invoices == [org_id]
    limits = (
        await session.execute(
            text("SELECT limits FROM org_quota_policy WHERE organization_id = :o"), {"o": org_id}
        )
    ).scalar_one()
    assert limits == TEAM_LIMITS


@pytest.mark.asyncio
async def test_unbound_strict_session_cannot_write_invoices_without_binding(
    rls_probe_session: RlsProbe,
    monkeypatch: pytest.MonkeyPatch,
    fake_stripe: FakeStripe,  # noqa: F811
) -> None:
    """Without the binding the strict invoice insert is refused: the binding is what works."""

    async def _no_bind(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(settings, "rls_enforcement", RlsEnforcement.strict)
    monkeypatch.setattr(billing_events, "bind_resolved_tenant", _no_bind)
    session = rls_probe_session.session
    org, _ = await seed_org_user(session)
    org_id = org.id
    await BillingRepository().add_customer(
        session, organization_id=org_id, provider="stripe", customer_id="cus_nobind"
    )
    await session.execute(
        text(f"GRANT UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RLS_PROBE_ROLE}")
    )
    await rls_probe_session.become_probe(organization_id=None, mode="strict")
    await session.commit()
    invoice = stripe_invoice(org_id, customer="cus_nobind", invoice_id="in_nobind")
    invoice["subscription"] = None
    event = normalize_event(make_event("invoice.finalized", invoice, created=T1))
    with pytest.raises(Exception, match="row-level security"):
        await billing_events.process_event(session, event, payload_sha256="0" * 64)


@pytest.mark.asyncio
async def test_concurrent_duplicate_deliveries_apply_once(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as setup:
        org, _ = await seed_org_user(setup)
        org_id = org.id
        customer_id = f"cus_{org_id.hex}"
        await BillingRepository().add_customer(
            setup, organization_id=org_id, provider="stripe", customer_id=customer_id
        )
        await setup.commit()
    invoice = stripe_invoice(org_id, invoice_id=f"in_{org_id.hex}", customer=customer_id)
    invoice["subscription"] = None
    event_id = f"evt_{org_id.hex}"
    normalized = normalize_event(
        make_event("invoice.finalized", invoice, event_id=event_id, created=T1)
    )

    async def deliver() -> str:
        async with pg_session_factory() as session:
            outcome = await billing_events.process_event(
                session, normalized, payload_sha256="0" * 64
            )
            await asyncio.sleep(0.05)
            await session.commit()
            return outcome.status

    try:
        results = await asyncio.gather(deliver(), deliver())
        assert sorted(results) == ["duplicate", "processed"]
        async with pg_session_factory() as check:
            events = (
                await check.execute(
                    select(func.count())
                    .select_from(BillingWebhookEvent)
                    .where(BillingWebhookEvent.event_id == event_id)
                )
            ).scalar_one()
            invoices = (
                await check.execute(
                    select(func.count())
                    .select_from(BillingInvoice)
                    .where(BillingInvoice.organization_id == org_id)
                )
            ).scalar_one()
        assert (events, invoices) == (1, 1)
    finally:
        async with pg_session_factory() as cleanup:
            await cleanup.execute(
                delete(BillingWebhookEvent).where(BillingWebhookEvent.event_id == event_id)
            )
            await cleanup.execute(delete(Organization).where(Organization.id == org_id))
            await cleanup.commit()


@pytest.mark.asyncio
async def test_concurrent_retries_of_a_failed_event_apply_once(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Two retries of a ``failed`` event: the row lock makes the second a duplicate."""
    async with pg_session_factory() as setup:
        org, _ = await seed_org_user(setup)
        org_id = org.id
        customer_id = f"cus_{org_id.hex}"
        await BillingRepository().add_customer(
            setup, organization_id=org_id, provider="stripe", customer_id=customer_id
        )
        await setup.commit()
    invoice = stripe_invoice(org_id, invoice_id=f"in_r{org_id.hex}", customer=customer_id)
    invoice["subscription"] = None
    event_id = f"evt_r{org_id.hex}"
    normalized = normalize_event(
        make_event("invoice.finalized", invoice, event_id=event_id, created=T1)
    )
    async with pg_session_factory() as seed:
        await billing_events.mark_failed(
            seed, normalized, payload_sha256="0" * 64, error_code="processing_error"
        )
        await seed.commit()

    async def deliver() -> str:
        async with pg_session_factory() as session:
            outcome = await billing_events.process_event(
                session, normalized, payload_sha256="0" * 64
            )
            await asyncio.sleep(0.05)
            await session.commit()
            return outcome.status

    try:
        results = await asyncio.gather(deliver(), deliver())
        assert sorted(results) == ["duplicate", "processed"]
        async with pg_session_factory() as check:
            statuses = (
                (
                    await check.execute(
                        select(BillingWebhookEvent.status).where(
                            BillingWebhookEvent.event_id == event_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            invoices = (
                await check.execute(
                    select(func.count())
                    .select_from(BillingInvoice)
                    .where(BillingInvoice.organization_id == org_id)
                )
            ).scalar_one()
        assert (list(statuses), invoices) == (["processed"], 1)
    finally:
        async with pg_session_factory() as cleanup:
            await cleanup.execute(
                delete(BillingWebhookEvent).where(BillingWebhookEvent.event_id == event_id)
            )
            await cleanup.execute(delete(Organization).where(Organization.id == org_id))
            await cleanup.commit()
