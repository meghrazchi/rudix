"""Stripe webhook signature verification (pure; no I/O, no SDK).

Stripe signs ``f"{t}.{raw body}"`` with HMAC-SHA256 under the endpoint's signing secret and
sends ``Stripe-Signature: t=<unix seconds>,v1=<hex>[,v1=<hex>...][,v0=...]``. A header is
accepted when any ``v1`` matches the current or the previous secret (rotation) and ``t`` is
within the tolerance of ``now`` in either direction. Comparisons are constant-time.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.billing.providers.base import WebhookVerificationError

SIGNATURE_HEADER = "stripe-signature"
_MAX_HEADER_LENGTH = 4096
_MAX_SIGNATURES = 16
# ASCII only: ``str.isdigit`` accepts other scripts' digits and ``hmac.compare_digest``
# raises on non-ASCII text, so anything else must be rejected here, not answered with 500.
_DIGITS = frozenset("0123456789")
_HEX = frozenset("0123456789abcdef")


@dataclass(frozen=True)
class ParsedSignature:
    timestamp: int
    signatures: tuple[str, ...]


def parse_signature_header(header: str | None) -> ParsedSignature:
    """Parse ``t`` and every ``v1``; anything malformed is ``invalid_signature``."""
    if not header or len(header) > _MAX_HEADER_LENGTH:
        raise WebhookVerificationError("invalid_signature")
    timestamp: int | None = None
    signatures: list[str] = []
    for part in header.split(","):
        key, sep, value = part.strip().partition("=")
        if not sep or not value:
            raise WebhookVerificationError("invalid_signature")
        if key == "t":
            if timestamp is not None or not set(value) <= _DIGITS:
                raise WebhookVerificationError("invalid_signature")
            timestamp = int(value)
        elif key == "v1":
            candidate = value.strip().lower()
            if not candidate or not set(candidate) <= _HEX:
                raise WebhookVerificationError("invalid_signature")
            signatures.append(candidate)
    if timestamp is None or not signatures or len(signatures) > _MAX_SIGNATURES:
        raise WebhookVerificationError("invalid_signature")
    return ParsedSignature(timestamp=timestamp, signatures=tuple(signatures))


def compute_signature(secret: str, timestamp: int, payload: bytes) -> str:
    signed = str(timestamp).encode("ascii") + b"." + payload
    return hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()


def verify_signature(
    *,
    payload: bytes,
    header: str | None,
    secrets: Sequence[str],
    now_unix: int,
    tolerance_seconds: int,
) -> int:
    """Return the signed timestamp, or raise :class:`WebhookVerificationError`.

    The signature is checked before the timestamp so an unsigned request never learns
    whether its timestamp was acceptable.
    """
    parsed = parse_signature_header(header)
    usable = [secret for secret in secrets if secret]
    if not usable:
        raise WebhookVerificationError("invalid_signature")
    matched = False
    for secret in usable:
        expected = compute_signature(secret, parsed.timestamp, payload)
        for candidate in parsed.signatures:
            if hmac.compare_digest(expected, candidate):
                matched = True
    if not matched:
        raise WebhookVerificationError("invalid_signature")
    if abs(now_unix - parsed.timestamp) > tolerance_seconds:
        raise WebhookVerificationError("stale_timestamp")
    return parsed.timestamp


def build_signature_header(secret: str, timestamp: int, payload: bytes) -> str:
    """Header as Stripe sends it; used by tests and local tooling."""
    return f"t={timestamp},v1={compute_signature(secret, timestamp, payload)}"
