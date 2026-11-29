"""Billing and plan settings (0.9.0).

S1 adds the module with the provider selector (``none`` keeps the usage-derived billing of
earlier releases); B1 and B2 add their fields under their markers and their checks in
:func:`validate_billing`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr

from app.core.settings.enums import Environment

if TYPE_CHECKING:
    from app.core.config import Settings


class BillingSettings(BaseModel):
    # ``none``: no payment provider (manual plans, usage-derived invoices); ``stripe``: B1.
    billing_provider: Literal["none", "stripe"] = "none"

    # v090-B1
    # Stripe (R09-03). Secrets are read from the environment only and never logged or
    # returned; ``*_previous`` verifies webhooks during a signing-secret rotation.
    stripe_secret_key: SecretStr | None = None
    stripe_webhook_secret: SecretStr | None = None
    stripe_webhook_secret_previous: SecretStr | None = None
    stripe_api_base: AnyHttpUrl = AnyHttpUrl("https://api.stripe.com")
    # Pinned: the documented endpoints B1 calls (``GET /v1/invoices/upcoming`` for the
    # proration preview, subscription-level ``current_period_*``) belong to this version.
    stripe_api_version: str = Field(default="2024-06-20", min_length=10, max_length=40)
    billing_webhook_tolerance_seconds: int = Field(default=300, ge=30, le=900)
    billing_grace_period_days: int = Field(default=7, ge=0, le=60)
    # Plan applied when a subscription ends or its grace period runs out; unset keeps limits.
    billing_fallback_plan_key: str | None = Field(default=None, max_length=64)
    billing_reconcile_interval_seconds: int = Field(default=3600, ge=300, le=86400)
    billing_checkout_success_path: str = "/settings?tab=billing&checkout=success"
    billing_checkout_cancel_path: str = "/settings?tab=billing&checkout=cancel"
    billing_proration_behavior: Literal["create_prorations", "always_invoice", "none"] = (
        "create_prorations"
    )
    billing_provider_timeout_seconds: float = Field(default=10, gt=0, le=60)

    # v090-B2

    # v100-B1
    # Webhook event rows (dedupe and audit of deliveries) older than this are deleted daily by
    # ``billing.purge_webhook_events``. A replay older than the stored subscription state is
    # still ignored after its row is gone (``last_event_created_at``).
    billing_webhook_event_retention_days: int = Field(default=90, ge=7, le=3650)


def validate_billing(settings: Settings) -> None:
    """Cross-field checks for billing; called from ``Settings.validate_consistency``."""
    # v090-B1
    _validate_payments(settings)
    # v090-B2
    # v100-B1: the retention window must outlast the webhook timestamp tolerance.
    retention_seconds = settings.billing_webhook_event_retention_days * 86400
    if retention_seconds <= settings.billing_webhook_tolerance_seconds:
        raise ValueError(
            "BILLING_WEBHOOK_EVENT_RETENTION_DAYS must exceed BILLING_WEBHOOK_TOLERANCE_SECONDS"
        )


def _validate_payments(settings: Settings) -> None:
    for name in ("billing_checkout_success_path", "billing_checkout_cancel_path"):
        value = getattr(settings, name)
        if not value.startswith("/") or value.startswith("//"):
            raise ValueError(f"{name.upper()} must be a path starting with a single '/'")
    if settings.billing_provider != "stripe":
        return
    if settings.stripe_secret_key is None or not settings.stripe_secret_key.get_secret_value():
        raise ValueError("STRIPE_SECRET_KEY is required when BILLING_PROVIDER=stripe")
    secret = settings.stripe_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise ValueError("STRIPE_WEBHOOK_SECRET is required when BILLING_PROVIDER=stripe")
    if settings.environment in {Environment.staging, Environment.production}:
        if settings.stripe_api_base.scheme != "https":
            raise ValueError("STRIPE_API_BASE must use https in staging and production")
