"""Build the configured payment provider (``BILLING_PROVIDER``).

``none`` (default) returns :class:`NonePaymentProvider`. Tests replace the provider with
:func:`set_payment_provider_override` (a Stripe adapter on ``httpx.MockTransport``); nothing
else constructs provider clients.
"""

from __future__ import annotations

from typing import Any

from app.core.config import settings as app_settings
from app.domains.billing.providers.base import PaymentProvider
from app.domains.billing.providers.none_provider import NonePaymentProvider
from app.domains.billing.providers.stripe.adapter import build_stripe_provider

_override: PaymentProvider | None = None


def build_payment_provider(settings: Any) -> PaymentProvider:
    if settings.billing_provider != "stripe":
        return NonePaymentProvider()
    secrets = tuple(
        secret.get_secret_value()
        for secret in (settings.stripe_webhook_secret, settings.stripe_webhook_secret_previous)
        if secret is not None and secret.get_secret_value()
    )
    secret_key = settings.stripe_secret_key
    return build_stripe_provider(
        secret_key=secret_key.get_secret_value() if secret_key is not None else "",
        webhook_secrets=secrets,
        api_base=str(settings.stripe_api_base),
        api_version=settings.stripe_api_version,
        timeout_seconds=float(settings.billing_provider_timeout_seconds),
        webhook_tolerance_seconds=settings.billing_webhook_tolerance_seconds,
        proration_behavior=settings.billing_proration_behavior,
    )


def get_payment_provider() -> PaymentProvider:
    if _override is not None:
        return _override
    return build_payment_provider(app_settings)


def payments_enabled() -> bool:
    return get_payment_provider().name != "none"


def set_payment_provider_override(provider: PaymentProvider | None) -> None:
    global _override
    _override = provider
