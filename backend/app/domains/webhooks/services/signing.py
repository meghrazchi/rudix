"""Signed webhook deliveries (1.9.0, R19-07).

The signing secret of a webhook is stored encrypted under the model credential key ring
(``MODEL_CREDENTIAL_ENCRYPTION_KEYS``, R11-01), next to the hash of F166. A webhook without
such a copy stays unsigned until its secret is rotated: one created before this release, one
created while no key ring is configured, or one that was imported.

A webhook that has a stored secret is never sent unsigned: when the secret cannot be decrypted
the delivery fails.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.domains.webhooks.services.webhooks_service import WebhooksService
from app.models.webhook import Webhook
from app.shared.crypto.credential_cipher import (
    CredentialCipher,
    CredentialEncryptionError,
    EncryptedCredentialPayload,
)

SIGNING_FAILED = "The webhook's signing secret is not available"

_logger = get_logger("events.webhooks")


class SigningUnavailableError(Exception):
    """The stored secret cannot be decrypted, so the delivery must not be sent."""


def _encrypt(raw_secret: str) -> EncryptedCredentialPayload:
    return CredentialCipher.for_model_credentials().encrypt(raw_secret)


async def protect_secret(raw_secret: str) -> EncryptedCredentialPayload | None:
    """The encrypted copy, or ``None`` when no key ring is configured. In a thread: the
    fingerprint is a deliberately slow hash."""
    try:
        return await asyncio.to_thread(_encrypt, raw_secret)
    except CredentialEncryptionError as exc:
        _logger.warning("webhooks.secret_not_stored", error_type=type(exc).__name__)
        return None


def store_secret(webhook: Webhook, payload: EncryptedCredentialPayload | None) -> None:
    webhook.encrypted_secret = payload.ciphertext if payload else None
    webhook.encryption_key_id = payload.key_id if payload else None
    webhook.encryption_algorithm = payload.algorithm if payload else None
    webhook.secret_fingerprint = payload.fingerprint if payload else None


def signing_secret(webhook: Webhook) -> str | None:
    """``None``: this webhook is not signed."""
    if webhook.encrypted_secret is None:
        return None
    try:
        return CredentialCipher.for_model_credentials().decrypt(
            webhook.encrypted_secret, key_id=webhook.encryption_key_id
        )
    except CredentialEncryptionError as exc:
        _logger.error(
            "webhooks.signing_failed",
            organization_id=str(webhook.organization_id),
            webhook_id=str(webhook.id),
            error_type=type(exc).__name__,
        )
        raise SigningUnavailableError(SIGNING_FAILED) from exc


def signed_request(
    body: dict[str, Any], *, secret: str | None, delivery_id: UUID | None = None
) -> tuple[bytes, dict[str, str]]:
    """``(content, headers)``. The signature covers ``{timestamp}.{content}``."""
    content = json.dumps(body, separators=(",", ":")).encode()
    timestamp = int(datetime.now(UTC).timestamp())
    headers = {
        "Content-Type": "application/json",
        "X-Rudix-Timestamp": str(timestamp),
        "X-Rudix-Webhook-ID": str(body["webhook_id"]),
        "X-Rudix-Event": str(body["event"]),
    }
    if delivery_id is not None:
        headers["X-Rudix-Delivery-ID"] = str(delivery_id)
    if secret is not None:
        signature, _ = WebhooksService.sign_payload(secret, content, timestamp)
        headers["X-Rudix-Signature-256"] = f"sha256={signature}"
    return content, headers
