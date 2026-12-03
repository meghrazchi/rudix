from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.billing.schemas.billing import (
    BillingContactUpdateRequest,
    BillingCycle,
    BillingDateRange,
    BillingPlanStatus,
    InvoiceStatus,
)
from app.domains.billing.services import billing_service
from app.domains.billing.services import usage_billing as mod
from app.domains.billing.services.billing_service import BillingService
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.quota.repositories.quota_repository import QuotaRepository
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import UsageEvent
from app.models.user import User

svc = BillingService()
quota_repo = QuotaRepository()
GB = 1024**3


async def _org(db: AsyncSession, *, role: str = "owner", name: str = "Billing Org") -> tuple:  # type: ignore[type-arg]
    org = Organization(name=name, slug=f"bill-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"b-{uuid4()}", email=f"{uuid4().hex[:6]}@b.test"
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    await db.flush()
    return org, user


# ------------------------------------------------------------------ pure helpers


def test_range_and_unit_helpers() -> None:
    for name, days in (
        (BillingDateRange.seven_days, 6),
        (BillingDateRange.thirty_days, 29),
        (BillingDateRange.ninety_days, 89),
    ):
        start, end = mod._parse_range(name)
        assert (end - start).days == days
    start, end = mod._parse_range(BillingDateRange.billing_period)
    assert start.day == 1 and (start.hour, start.minute, start.second) == (0, 0, 0)
    assert mod._start_of_month(datetime(2026, 5, 17, 9, 30, tzinfo=UTC)) == datetime(
        2026, 5, 1, tzinfo=UTC
    )
    assert mod._to_gb(None) is None and mod._to_gb(GB) == 1.0 and mod._to_gb(GB // 3) == 0.333
    assert mod._limit_value(None, "x") is None and mod._limit_value({}, "x") is None
    assert mod._limit_value({"x": 5.9}, "x") == 5 and mod._limit_value({"x": "5"}, "x") is None
    assert mod._usage_event_matches("agent.run", ("evaluation.", "agent.")) is True
    assert mod._usage_event_matches("chat.query", ("agent.",)) is False


def test_payment_summary_is_always_masked() -> None:
    managed = "Managed securely in the billing portal"
    assert mod._masked_payment_summary(None) == managed
    assert mod._masked_payment_summary("   ") == managed
    assert mod._masked_payment_summary(" Visa **** 4242 ") == "Visa **** 4242"


def test_provider_amount_and_status_helpers() -> None:
    assert billing_service.minor_to_major(1999, "usd") == 19.99
    assert billing_service.minor_to_major(1999, "JPY") == 1999.0
    assert billing_service._invoice_status("paid") == InvoiceStatus.paid
    assert billing_service._invoice_status("something-new") == InvoiceStatus.open


def test_sanitize_contact_payload_drops_unknown_and_non_string_fields() -> None:
    contact = mod._sanitize_contact_payload(
        {
            "email": "a@b.test",
            "name": 5,
            "city": "Berlin",
            "card_number": "4242424242424242",
            "billing_provider_id": "prov_123",
        }
    )
    assert contact.email == "a@b.test" and contact.name is None and contact.city == "Berlin"
    assert "4242" not in contact.model_dump_json() and "prov_123" not in contact.model_dump_json()


# ------------------------------------------------------------------ plan / quotas


@pytest.mark.asyncio
async def test_plan_info_self_hosted_without_policy(db_session: AsyncSession) -> None:
    org, _ = await _org(db_session)
    plan = await svc.get_plan_info(db_session, organization_id=org.id)
    assert plan.plan_name == "Self-hosted" and plan.status == BillingPlanStatus.self_hosted
    assert plan.billing_cycle is None and plan.renewal_date is None
    assert plan.can_manage_subscription is False and plan.can_cancel_plan is False
    assert plan.seats_used == 1


@pytest.mark.asyncio
async def test_plan_info_managed_reports_limits_and_usage(db_session: AsyncSession) -> None:
    org, _ = await _org(db_session)
    await quota_repo.upsert_policy(
        db_session,
        organization_id=org.id,
        limits={
            "seats": {"hard_limit": 5},
            "storage_bytes": {"hard_limit": 2 * GB},
            "questions": {"hard_limit": 100},
        },
        updated_by_id=None,
    )
    await quota_repo.upsert_usage(
        db_session, organization_id=org.id, quota_type="storage_bytes", current_value=GB
    )
    await quota_repo.upsert_usage(
        db_session, organization_id=org.id, quota_type="questions", current_value=7
    )
    plan = await svc.get_plan_info(db_session, organization_id=org.id)
    assert plan.plan_name == "Managed plan" and plan.status == BillingPlanStatus.active
    assert plan.billing_cycle == BillingCycle.monthly and plan.renewal_date is not None
    assert plan.seats_included == 5
    assert (plan.storage_used_gb, plan.storage_included_gb) == (1.0, 2.0)
    assert (plan.monthly_questions_used, plan.monthly_questions_included) == (7, 100)
    assert plan.can_manage_subscription is True

    quotas = {q.resource: q for q in await svc.get_quotas(db_session, organization_id=org.id)}
    assert set(quotas) == {
        "seats",
        "uploads",
        "storage_bytes",
        "questions",
        "tokens",
        "evaluations",
        "agent_runs",
        "connectors",
    }
    assert (quotas["seats"].used, quotas["seats"].limit) == (1.0, 5.0)
    assert (quotas["storage_bytes"].used, quotas["storage_bytes"].limit) == (1.0, 2.0)
    assert (quotas["questions"].used, quotas["questions"].limit) == (7.0, 100.0)
    assert quotas["storage_bytes"].unit == "GB" and quotas["questions"].unit == "questions"


@pytest.mark.asyncio
async def test_quotas_and_plan_are_organization_scoped(db_session: AsyncSession) -> None:
    org_a, _ = await _org(db_session)
    org_b, _ = await _org(db_session)
    await quota_repo.upsert_usage(
        db_session, organization_id=org_a.id, quota_type="tokens", current_value=999
    )
    plan_b = await svc.get_plan_info(db_session, organization_id=org_b.id)
    assert plan_b.token_allowance_used == 0
    plan_a = await svc.get_plan_info(db_session, organization_id=org_a.id)
    assert plan_a.token_allowance_used == 999


# ------------------------------------------------------------------ usage summary


@pytest.mark.asyncio
async def test_usage_summary_aggregates_events_and_documents(db_session: AsyncSession) -> None:
    org, user = await _org(db_session)
    other_org, _ = await _org(db_session)
    repo = DocumentRepository()
    for status in ("indexed", "indexed", "failed", "unsupported"):
        doc = await repo.create_document(
            db_session,
            organization_id=org.id,
            uploaded_by_user_id=user.id,
            filename=f"{status}.pdf",
            file_type="pdf",
            storage_bucket="documents",
            storage_object_key=f"seed/{uuid4()}.pdf",
            status=status,
        )
        doc.chunk_count = 3
    events = [
        ("chat.query", 100, 20, "0.5", {"confidence_score": 0.8, "latency_ms": 100}),
        ("chat.stream", 50, 10, "0.25", {"confidence_score": 0.6, "latency_ms": 300}),
        ("evaluation.run", None, None, None, {}),
        ("evaluation.chat_completion", 0, 0, None, {"evaluation_run_id": "run-1"}),
        ("evaluation.chat_completion", 0, 0, None, {"evaluation_run_id": "run-1"}),
        ("evaluation.chat_completion", 0, 0, None, {"evaluation_run_id": "run-1"}),
        ("agent.run", 0, 0, None, {"confidence_score": "bad"}),
        ("connector.sync", 5, 5, None, {}),
        ("sync.poll", 0, 0, None, {}),
    ]
    for event_type, tokens_in, tokens_out, cost, metadata in events:
        db_session.add(
            UsageEvent(
                organization_id=org.id,
                user_id=user.id,
                event_type=event_type,
                input_tokens=tokens_in,
                output_tokens=tokens_out,
                cost_usd=Decimal(cost) if cost else None,
                metadata_json=metadata,
            )
        )
    db_session.add(UsageEvent(organization_id=other_org.id, event_type="chat.query"))
    await db_session.flush()

    summary = await svc.get_usage_summary(db_session, organization_id=org.id)
    assert summary.documents_uploaded == 4 and summary.indexed_documents == 2
    assert summary.failed_indexing_jobs == 2 and summary.total_chunks == 12
    # One legacy evaluation event + three questions of one chat-pipeline run: two runs.
    assert summary.questions_asked == 2 and summary.evaluation_runs == 2
    assert summary.agent_runs == 1 and summary.connector_sync_jobs == 2
    assert summary.avg_confidence == 0.7 and summary.avg_latency_ms == 200.0
    assert (summary.input_tokens, summary.output_tokens) == (155, 35)
    assert summary.estimated_llm_cost_usd == 0.75

    empty_org, _ = await _org(db_session)
    empty = await svc.get_usage_summary(
        db_session, organization_id=empty_org.id, range_name=BillingDateRange.seven_days
    )
    assert empty.avg_confidence is None and empty.avg_latency_ms is None
    assert empty.input_tokens is None and empty.estimated_llm_cost_usd is None


# ------------------------------------------------------------------ invoices / contact / portal


@pytest.mark.asyncio
async def test_invoices_only_for_managed_orgs(db_session: AsyncSession) -> None:
    org, user = await _org(db_session)
    assert await svc.get_invoices(db_session, organization_id=org.id) == []

    await quota_repo.upsert_policy(
        db_session, organization_id=org.id, limits={}, updated_by_id=None
    )
    now = datetime.now(UTC)
    previous = mod._start_of_month(mod._start_of_month(now) - timedelta(days=1)) + timedelta(days=2)
    current_event = UsageEvent(
        organization_id=org.id, user_id=user.id, event_type="chat.query", cost_usd=Decimal("1.5")
    )
    previous_event = UsageEvent(
        organization_id=org.id, user_id=user.id, event_type="chat.query", cost_usd=Decimal("4.25")
    )
    db_session.add_all([current_event, previous_event])
    await db_session.flush()
    previous_event.created_at = previous
    current_event.created_at = mod._start_of_month(now) + timedelta(seconds=1)
    await db_session.flush()

    invoices = await svc.get_invoices(db_session, organization_id=org.id)
    assert [i.status for i in invoices] == [InvoiceStatus.paid, InvoiceStatus.open]
    assert [i.amount_usd for i in invoices] == [4.25, 1.5]
    assert invoices[1].id == f"inv-{mod._start_of_month(now).strftime('%Y%m')}"
    assert all(i.download_url is None for i in invoices)


@pytest.mark.asyncio
async def test_billing_contact_uses_owner_and_never_exposes_card_data(
    db_session: AsyncSession,
) -> None:
    org, owner = await _org(db_session, role="billing_admin", name="Acme GmbH")
    contact = await svc.get_billing_contact(db_session, organization_id=org.id)
    assert contact.email == owner.email and contact.name == "Acme GmbH"
    assert contact.payment_method_summary == "Managed securely in the billing portal"
    assert "4242" not in contact.model_dump_json() and "prov_123" not in contact.model_dump_json()

    plain_org, _ = await _org(db_session, role="member")
    assert (await svc.get_billing_contact(db_session, organization_id=plain_org.id)).email is None

    updated = await svc.update_billing_contact(
        db_session,
        organization_id=org.id,
        payload=BillingContactUpdateRequest(
            city="Berlin", tax_id="DE123", payment_method_summary="Visa **** 4242"
        ),
    )
    assert updated.city == "Berlin" and updated.tax_id == "DE123"
    assert updated.email == owner.email  # untouched fields keep their value
    # the caller can never overwrite the masked payment summary
    assert updated.payment_method_summary == "Managed securely in the billing portal"


@pytest.mark.asyncio
async def test_billing_contact_for_unknown_org_is_empty(db_session: AsyncSession) -> None:
    contact = await svc.get_billing_contact(db_session, organization_id=uuid4())
    assert contact.email is None and contact.name is None


@pytest.mark.asyncio
async def test_portal_session_points_at_frontend_settings(db_session: AsyncSession) -> None:
    org, _ = await _org(db_session)
    session = await svc.create_portal_session(db_session, organization_id=org.id)
    assert session.url == f"{str(settings.frontend_base_url).rstrip('/')}/settings?tab=billing"
    assert session.expires_at is not None and session.expires_at > datetime.now(UTC)
