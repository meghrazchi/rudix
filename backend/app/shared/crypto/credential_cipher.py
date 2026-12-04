"""Credential cipher with an optional key ring (R11-01).

``CredentialCipher`` encrypts with Fernet. In single-key mode (connectors, bots, MFA) it holds
one key. In key-ring mode (``MODEL_CREDENTIAL_ENCRYPTION_KEYS``) the first entry encrypts and
every entry can decrypt, selected by the ``key_id`` stored beside the ciphertext, so the master
key can be rotated without downtime.

Encryption is unchanged since the connector cipher: Fernet, with the key derived by
``_derive_fernet_key``, so every stored ciphertext still decrypts. The fingerprint stored beside
a ciphertext (to recognise the same secret without decrypting it) is PBKDF2-HMAC-SHA256 over the
secret, peppered with a per-key value derived from the master key by HKDF. Secrets can be
passwords (connector basic auth), so a fast hash is not used. Fingerprints written before this
change (HMAC-SHA256) remain on their rows until the secret is next written; nothing compares a
new fingerprint with an old one except the model-key "unchanged" check, which then stores the
key again.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from pydantic import SecretStr

from app.core.config import Environment, settings
from app.shared.crypto.key_ring import parse_key_ring

# OWASP's PBKDF2-HMAC-SHA256 work factor. Changing it changes every new fingerprint.
FINGERPRINT_ITERATIONS = 600_000
_FINGERPRINT_INFO = b"rudix-credential-fingerprint-v2"


class CredentialEncryptionError(RuntimeError):
    """Raised when connector credential encryption or decryption fails."""


class CredentialKeyUnavailableError(CredentialEncryptionError):
    """Raised when the key a ciphertext was written with is not in the key ring."""

    def __init__(self, key_id: str | None) -> None:
        super().__init__("credential encryption key is not available")
        self.key_id = key_id


class EncryptedCredentialPayload(NamedTuple):
    ciphertext: str
    key_id: str
    algorithm: str
    fingerprint: str


@dataclass(frozen=True)
class _RingKey:
    key_id: str
    fernet: Fernet
    fingerprint_key: bytes


def _build_key(key_id: str, secret: str) -> _RingKey:
    return _RingKey(
        key_id=key_id,
        fernet=Fernet(_derive_fernet_key(secret)),
        fingerprint_key=_derive_fingerprint_key(secret),
    )


class CredentialCipher:
    algorithm = "fernet-sha256-v1"

    def __init__(self, *, secret: SecretStr | str | None = None, key_id: str | None = None) -> None:
        resolved_secret = self._resolve_secret(secret)
        resolved_id = (key_id or settings.connector_credential_encryption_key_id).strip()
        if not resolved_id:
            raise CredentialEncryptionError("connector credential encryption key id is required")
        self._keys: dict[str, _RingKey] = {resolved_id: _build_key(resolved_id, resolved_secret)}
        self.key_id = resolved_id

    @classmethod
    def from_key_ring(cls, entries: Iterable[tuple[str, str]]) -> CredentialCipher:
        """Build a cipher from ``(key_id, key)`` pairs; the first pair encrypts."""
        cipher = cls.__new__(cls)
        cipher._keys = {}
        for key_id, secret in entries:
            if key_id in cipher._keys:
                raise CredentialEncryptionError("key ring contains a duplicate key id")
            cipher._keys[key_id] = _build_key(key_id, secret)
        if not cipher._keys:
            raise CredentialEncryptionError("credential key ring is empty")
        cipher.key_id = next(iter(cipher._keys))
        return cipher

    @classmethod
    def for_model_credentials(cls) -> CredentialCipher:
        """Cipher for organization model credentials; never falls back to other secrets."""
        raw = settings.model_credential_encryption_keys
        try:
            entries = parse_key_ring(raw.get_secret_value() if raw is not None else None)
        except ValueError as exc:
            raise CredentialEncryptionError(str(exc)) from exc
        if not entries:
            raise CredentialKeyUnavailableError(None)
        return cls.from_key_ring(entries)

    @property
    def key_ids(self) -> tuple[str, ...]:
        return tuple(self._keys)

    def encrypt(self, cleartext: str) -> EncryptedCredentialPayload:
        key = self._keys[self.key_id]
        ciphertext = key.fernet.encrypt(cleartext.encode("utf-8")).decode("ascii")
        return EncryptedCredentialPayload(
            ciphertext=ciphertext,
            key_id=self.key_id,
            algorithm=self.algorithm,
            fingerprint=self.fingerprint(cleartext),
        )

    def decrypt(self, ciphertext: str, *, key_id: str | None = None) -> str:
        key = self._keys.get(key_id if key_id is not None else self.key_id)
        if key is None:
            raise CredentialKeyUnavailableError(key_id)
        try:
            return key.fernet.decrypt(ciphertext.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise CredentialEncryptionError("connector credential could not be decrypted") from exc

    def fingerprint(self, cleartext: str, *, key_id: str | None = None) -> str:
        """Peppered PBKDF2 fingerprint (64 hex characters); pass a row's ``key_id`` to compare
        against rows not yet rotated."""
        key = self._keys.get(key_id if key_id is not None else self.key_id)
        if key is None:
            raise CredentialKeyUnavailableError(key_id)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=key.fingerprint_key,
            iterations=FINGERPRINT_ITERATIONS,
        )
        return kdf.derive(cleartext.encode("utf-8")).hex()

    @staticmethod
    def _resolve_secret(secret: SecretStr | str | None) -> str:
        if isinstance(secret, SecretStr):
            value = secret.get_secret_value()
        elif isinstance(secret, str):
            value = secret
        elif settings.connector_credential_encryption_key is not None:
            value = settings.connector_credential_encryption_key.get_secret_value()
        elif settings.environment in {Environment.development, Environment.test}:
            value = settings.app_auth_secret.get_secret_value()
        else:
            raise CredentialEncryptionError(
                "connector_credential_encryption_key is required outside development/test"
            )

        cleaned = value.strip()
        if not cleaned:
            raise CredentialEncryptionError("connector credential encryption secret is empty")
        return cleaned


def _derive_fingerprint_key(secret: str) -> bytes:
    """Per-key fingerprint pepper, independent of the Fernet key derived from the same secret."""
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_FINGERPRINT_INFO)
    return hkdf.derive(secret.encode("utf-8"))


def _derive_fernet_key(secret: str) -> bytes:
    """Unchanged since the connector cipher: stored ciphertexts depend on it."""
    raw_secret = secret.encode("utf-8")
    try:
        Fernet(raw_secret)  # type: ignore[misc]
    except Exception:
        return base64.urlsafe_b64encode(hashlib.sha256(raw_secret).digest())
    return raw_secret
