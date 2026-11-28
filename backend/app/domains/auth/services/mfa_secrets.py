"""MFA secret encryption and recovery-code hashing (R09-02).

TOTP secrets are encrypted with :class:`CredentialCipher` under ``AUTH_MFA_ENCRYPTION_KEY``
(falling back to the connector credential key resolution) and ``AUTH_MFA_ENCRYPTION_KEY_ID``.
Recovery codes are 10 Crockford base32 characters shown as ``xxxxx-xxxxx`` and stored only as
HMAC-SHA256 digests under a key derived from the same secret (label ``rudix-mfa-recovery``).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from typing import Literal

from app.core.config import settings
from app.domains.connectors.services.credential_crypto import (
    CredentialCipher,
    CredentialEncryptionError,
    EncryptedCredentialPayload,
)

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RECOVERY_CODE_LENGTH = 10
_RECOVERY_LABEL = b"rudix-mfa-recovery"
# Crockford decoding: ambiguous letters read as the digits they resemble.
_CROCKFORD_ALIASES = str.maketrans({"I": "1", "L": "1", "O": "0"})


# 1.0.0 (B1): a fixed reason per failure, safe for logs and metric labels (no key id, no text).
MfaSecretReason = Literal["key_id_mismatch", "decrypt_failed", "key_unavailable"]
MFA_SECRET_REASONS: tuple[str, ...] = MfaSecretReason.__args__  # type: ignore[attr-defined]


class MfaSecretError(RuntimeError):
    """A stored secret cannot be decrypted (wrong key or key id), or no key is configured."""

    def __init__(self, message: str, *, reason: MfaSecretReason = "decrypt_failed") -> None:
        super().__init__(message)
        self.reason: MfaSecretReason = reason


def _cipher() -> CredentialCipher:
    try:
        return CredentialCipher(
            secret=settings.auth_mfa_encryption_key,
            key_id=settings.auth_mfa_encryption_key_id,
        )
    except CredentialEncryptionError as exc:
        raise MfaSecretError(
            "MFA encryption key is not available", reason="key_unavailable"
        ) from exc


def encrypt_secret(secret: str) -> EncryptedCredentialPayload:
    return _cipher().encrypt(secret)


def decrypt_secret(ciphertext: str, *, key_id: str | None) -> str:
    cipher = _cipher()
    if key_id is not None and key_id != cipher.key_id:
        raise MfaSecretError(
            "MFA secret was encrypted with a different key id", reason="key_id_mismatch"
        )
    try:
        return cipher.decrypt(ciphertext)
    except CredentialEncryptionError as exc:
        raise MfaSecretError("MFA secret could not be decrypted") from exc


def _recovery_key() -> bytes:
    try:
        resolved = CredentialCipher._resolve_secret(settings.auth_mfa_encryption_key)
    except CredentialEncryptionError as exc:
        raise MfaSecretError(
            "MFA encryption key is not available", reason="key_unavailable"
        ) from exc
    return hmac.new(resolved.encode("utf-8"), _RECOVERY_LABEL, hashlib.sha256).digest()


def generate_recovery_code() -> str:
    raw = "".join(secrets.choice(CROCKFORD_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
    half = RECOVERY_CODE_LENGTH // 2
    return f"{raw[:half]}-{raw[half:]}".lower()


def normalize_recovery_code(code: str) -> str | None:
    cleaned = code.strip().upper().replace("-", "").replace(" ", "").translate(_CROCKFORD_ALIASES)
    if len(cleaned) != RECOVERY_CODE_LENGTH:
        return None
    if any(char not in CROCKFORD_ALPHABET for char in cleaned):
        return None
    return cleaned


def hash_recovery_code(code: str) -> str | None:
    normalized = normalize_recovery_code(code)
    if normalized is None:
        return None
    return hmac.new(_recovery_key(), normalized.encode("ascii"), hashlib.sha256).hexdigest()


def generate_recovery_codes(count: int) -> tuple[list[str], list[str]]:
    """``count`` new codes and their hashes (codes are unique within the set)."""
    codes: list[str] = []
    seen: set[str] = set()
    while len(codes) < count:
        code = generate_recovery_code()
        if code in seen:  # pragma: no cover - 32^10 space; a collision is astronomically rare
            continue
        seen.add(code)
        codes.append(code)
    hashes = [hash_recovery_code(code) or "" for code in codes]
    return codes, hashes
