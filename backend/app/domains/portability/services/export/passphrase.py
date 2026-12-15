"""Short-lived passphrase envelope for the export task (R17-04).

The archive passphrase is never stored in the database and never logged. A Celery message
travels through the broker, so the API seals the passphrase with the existing credential
cipher (Fernet, ``CONNECTOR_CREDENTIAL_ENCRYPTION_KEY``) and sends only the envelope as the
task argument ``passphrase_envelope``; the worker opens it once. The envelope expires: the
worker refuses one older than ``PORTABILITY_PASSPHRASE_ENVELOPE_SECONDS`` (default one hour),
so a message stuck in the queue cannot be replayed later. Residual risk: anyone holding both
the broker message and the credential key can read the passphrase until it expires; the
envelope is dropped from the task result and never persisted by the application.
"""

from __future__ import annotations

import json
import time

from app.core.config import settings
from app.shared.crypto.credential_cipher import CredentialCipher, CredentialEncryptionError


class PassphraseEnvelopeError(Exception):
    """The envelope is invalid or expired (the message carries no detail)."""


def seal_passphrase(passphrase: str, *, now: float | None = None) -> str:
    payload = json.dumps({"p": passphrase, "t": int(now if now is not None else time.time())})
    return CredentialCipher().encrypt(payload).ciphertext


def open_passphrase(
    envelope: str, *, ttl_seconds: int | None = None, now: float | None = None
) -> str:
    try:
        data = json.loads(CredentialCipher().decrypt(envelope))
        passphrase, issued = str(data["p"]), int(data["t"])
    except (CredentialEncryptionError, KeyError, ValueError, TypeError) as exc:
        raise PassphraseEnvelopeError("passphrase envelope is invalid") from exc
    ttl = settings.portability_passphrase_envelope_seconds if ttl_seconds is None else ttl_seconds
    if (now if now is not None else time.time()) - issued > ttl:
        raise PassphraseEnvelopeError("passphrase envelope expired")
    return passphrase
