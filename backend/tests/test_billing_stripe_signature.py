"""Stripe webhook signature verification (0.9.0, B1, R09-03)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from app.domains.billing.providers.base import WebhookVerificationError
from app.domains.billing.providers.stripe.adapter import (
    StripePaymentProvider,
    normalize_event,
)
from app.domains.billing.providers.stripe.client import StripeClient
from app.domains.billing.providers.stripe.webhook_signature import (
    build_signature_header,
    compute_signature,
    parse_signature_header,
    verify_signature,
)

SECRET = "whsec_test_signature_placeholder"
OTHER = "whsec_test_other_placeholder"
NOW = 1_767_225_600
PAYLOAD = b'{"id":"evt_1","type":"invoice.paid"}'


def _verify(
    header: str | None,
    *,
    payload: bytes = PAYLOAD,
    secrets: tuple[str, ...] = (SECRET,),
    now: int = NOW,
) -> int:
    return verify_signature(
        payload=payload, header=header, secrets=secrets, now_unix=now, tolerance_seconds=300
    )


def test_valid_signature_returns_timestamp() -> None:
    assert _verify(build_signature_header(SECRET, NOW, PAYLOAD)) == NOW


def test_wrong_secret_is_rejected() -> None:
    with pytest.raises(WebhookVerificationError) as exc:
        _verify(build_signature_header(OTHER, NOW, PAYLOAD))
    assert exc.value.code == "invalid_signature"


def test_tampered_payload_is_rejected() -> None:
    header = build_signature_header(SECRET, NOW, PAYLOAD)
    with pytest.raises(WebhookVerificationError) as exc:
        _verify(header, payload=PAYLOAD.replace(b"invoice.paid", b"invoice.void"))
    assert exc.value.code == "invalid_signature"


@pytest.mark.parametrize("offset", [301, -301, 10_000])
def test_stale_and_future_timestamps_are_rejected(offset: int) -> None:
    timestamp = NOW - offset
    with pytest.raises(WebhookVerificationError) as exc:
        _verify(build_signature_header(SECRET, timestamp, PAYLOAD))
    assert exc.value.code == "stale_timestamp"


@pytest.mark.parametrize("offset", [300, -300, 0])
def test_timestamps_inside_tolerance_are_accepted(offset: int) -> None:
    assert _verify(build_signature_header(SECRET, NOW - offset, PAYLOAD)) == NOW - offset


def test_stale_timestamp_with_bad_signature_reports_invalid_signature() -> None:
    header = build_signature_header(OTHER, NOW - 10_000, PAYLOAD)
    with pytest.raises(WebhookVerificationError) as exc:
        _verify(header)
    assert exc.value.code == "invalid_signature"


def test_several_v1_values_any_match_is_accepted() -> None:
    good = compute_signature(SECRET, NOW, PAYLOAD)
    header = f"t={NOW},v1={'0' * 64},v1={good},v0=legacy"
    assert _verify(header) == NOW
    assert parse_signature_header(header).signatures == ("0" * 64, good)


def test_previous_secret_is_accepted_during_rotation() -> None:
    header = build_signature_header(OTHER, NOW, PAYLOAD)
    assert _verify(header, secrets=(SECRET, OTHER)) == NOW
    with pytest.raises(WebhookVerificationError):
        _verify(header, secrets=(SECRET, ""))


def test_no_usable_secret_is_rejected() -> None:
    with pytest.raises(WebhookVerificationError):
        _verify(build_signature_header(SECRET, NOW, PAYLOAD), secrets=("",))


@pytest.mark.parametrize(
    "header",
    [
        None,
        "",
        "garbage",
        f"v1={'a' * 64}",
        f"t={NOW}",
        f"t=abc,v1={'a' * 64}",
        f"t={NOW},t={NOW},v1={'a' * 64}",
        f"t={NOW},v1=",
        "t=" + "1" * 5000,
        f"t={NOW}," + ",".join(f"v1={i:064d}" for i in range(17)),
        # Non-ASCII digits and signatures: rejected as malformed, never a 500.
        f"t=²,v1={'a' * 64}",
        f"t=١٢٣,v1={'a' * 64}",
        f"t={NOW},v1=éé",
        f"t={NOW},v1={'z' * 64}",
    ],
)
def test_malformed_headers_are_rejected(header: str | None) -> None:
    with pytest.raises(WebhookVerificationError) as exc:
        _verify(header)
    assert exc.value.code == "invalid_signature"


def _provider() -> StripePaymentProvider:
    client = StripeClient(
        secret_key="sk_test_placeholder",
        api_base="https://api.stripe.test",
        api_version="2024-06-20",
        timeout_seconds=1,
    )
    return StripePaymentProvider(
        client=client,
        webhook_secrets=(SECRET,),
        webhook_tolerance_seconds=300,
        proration_behavior="create_prorations",
    )


def test_adapter_verifies_before_parsing_and_reads_header_case_insensitively() -> None:
    body = json.dumps(
        {"id": "evt_9", "type": "invoice.voided", "created": NOW, "data": {"object": {}}}
    ).encode()
    event = _provider().verify_and_parse_webhook(
        payload=body,
        headers={"stripe-signature": build_signature_header(SECRET, NOW, body)},
        now=datetime.fromtimestamp(NOW, tz=UTC),
    )
    assert event.type == "ignored" and event.raw_type == "invoice.voided"
    with pytest.raises(WebhookVerificationError) as exc:
        _provider().verify_and_parse_webhook(
            payload=b"not json", headers={}, now=datetime.fromtimestamp(NOW, tz=UTC)
        )
    assert exc.value.code == "invalid_signature"


@pytest.mark.parametrize("body", [b"not json", b"[1, 2]", b'{"id": "evt_1"}'])
def test_signed_but_unreadable_payload_is_invalid_payload(body: bytes) -> None:
    with pytest.raises(WebhookVerificationError) as exc:
        _provider().verify_and_parse_webhook(
            payload=body,
            headers={"Stripe-Signature": build_signature_header(SECRET, NOW, body)},
            now=datetime.fromtimestamp(NOW, tz=UTC),
        )
    assert exc.value.code == "invalid_payload"


def test_signed_event_with_malformed_object_is_invalid_payload() -> None:
    event = {
        "id": "evt_2",
        "type": "customer.subscription.updated",
        "created": NOW,
        "data": {"object": {"id": "sub_1"}},
    }
    with pytest.raises(WebhookVerificationError) as exc:
        normalize_event(event)
    assert exc.value.code == "invalid_payload"
    invoice_event = {**event, "type": "invoice.paid", "data": {"object": {}}}
    with pytest.raises(WebhookVerificationError):
        normalize_event(invoice_event)
