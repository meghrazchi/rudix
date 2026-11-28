from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class BillingPlanStatus(StrEnum):
    active = "active"
    trialing = "trialing"
    past_due = "past_due"
    cancelled = "cancelled"
    free = "free"
    self_hosted = "self_hosted"
    unknown = "unknown"


class BillingCycle(StrEnum):
    monthly = "monthly"
    annual = "annual"


class BillingDateRange(StrEnum):
    seven_days = "7d"
    thirty_days = "30d"
    ninety_days = "90d"
    billing_period = "billing_period"


class BillingPlanInfo(BaseModel):
    plan_name: str
    status: BillingPlanStatus
    billing_cycle: BillingCycle | None
    renewal_date: datetime | None
    trial_end_date: datetime | None
    seats_used: int | None
    seats_included: int | None
    storage_used_gb: float | None
    storage_included_gb: float | None
    monthly_questions_used: int | None
    monthly_questions_included: int | None
    token_allowance_used: int | None
    token_allowance_included: int | None
    evaluation_allowance_used: int | None
    evaluation_allowance_included: int | None
    agent_allowance_used: int | None
    agent_allowance_included: int | None
    connector_allowance_used: int | None
    connector_allowance_included: int | None
    can_manage_subscription: bool
    can_cancel_plan: bool


class BillingUsageSummary(BaseModel):
    range: dict[str, str]
    documents_uploaded: int | None
    indexed_documents: int | None
    storage_used_gb: float | None
    total_chunks: int | None
    questions_asked: int | None
    avg_confidence: float | None
    avg_latency_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_llm_cost_usd: float | None
    evaluation_runs: int | None
    agent_runs: int | None
    connector_sync_jobs: int | None
    failed_indexing_jobs: int | None


class BillingQuota(BaseModel):
    resource: str
    label: str
    used: float
    limit: float | None
    unit: str


class InvoiceStatus(StrEnum):
    paid = "paid"
    open = "open"
    void = "void"
    uncollectible = "uncollectible"


class Invoice(BaseModel):
    id: str
    date: datetime
    amount_usd: float
    status: InvoiceStatus
    download_url: str | None


class BillingContact(BaseModel):
    email: str | None = None
    name: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    tax_id: str | None = None
    payment_method_summary: str | None = None


class BillingContactUpdateRequest(BaseModel):
    email: str | None = Field(default=None, max_length=255)
    name: str | None = Field(default=None, max_length=255)
    address_line1: str | None = Field(default=None, max_length=255)
    address_line2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, max_length=255)
    state: str | None = Field(default=None, max_length=255)
    postal_code: str | None = Field(default=None, max_length=32)
    country: str | None = Field(default=None, max_length=64)
    tax_id: str | None = Field(default=None, max_length=64)
    payment_method_summary: str | None = None


class BillingPortalSession(BaseModel):
    url: str
    expires_at: datetime | None


# -- Payments (0.9.0, R09-03) --------------------------------------------------


class BillingInterval(StrEnum):
    month = "month"
    year = "year"


class BillingPlanPrice(BaseModel):
    interval: BillingInterval
    amount_minor: int
    currency: str


class BillingCatalogPlan(BaseModel):
    plan_key: str
    display_name: str
    prices: list[BillingPlanPrice]
    # Intervals the configured provider can sell (a provider price id exists).
    purchasable_intervals: list[BillingInterval]
    quota_limits: dict[str, dict[str, Any]]
    stage_limits: dict[str, bool] | None


class BillingPlansResponse(BaseModel):
    provider: str
    payments_enabled: bool
    plans: list[BillingCatalogPlan]


class BillingSubscriptionInfo(BaseModel):
    plan_key: str
    plan_name: str
    status: str
    interval: BillingInterval | None
    current_period_start: datetime | None
    current_period_end: datetime | None
    cancel_at_period_end: bool
    grace_until: datetime | None


class BillingSubscriptionResponse(BaseModel):
    provider: str
    payments_enabled: bool
    subscription: BillingSubscriptionInfo | None


_PLAN_KEY = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class CheckoutSessionRequest(BaseModel):
    plan_key: str = Field(min_length=1, max_length=64, pattern=_PLAN_KEY)
    interval: BillingInterval = BillingInterval.month


class CheckoutSessionResponse(BaseModel):
    session_id: str
    url: str


class PlanChangeRequest(BaseModel):
    plan_key: str = Field(min_length=1, max_length=64, pattern=_PLAN_KEY)
    interval: BillingInterval = BillingInterval.month


class PlanChangePreviewResponse(BaseModel):
    plan_key: str
    interval: BillingInterval
    currency: str
    amount_due_minor: int
    proration_minor: int
    next_billing_at: datetime | None


class CancelSubscriptionRequest(BaseModel):
    at_period_end: bool = True
