"""Compatibility re-export; the cipher lives in ``app.shared.crypto.credential_cipher``."""

from __future__ import annotations

from app.shared.crypto.credential_cipher import (
    CredentialCipher,
    CredentialEncryptionError,
    CredentialKeyUnavailableError,
    EncryptedCredentialPayload,
    _derive_fernet_key,
)

__all__ = [
    "CredentialCipher",
    "CredentialEncryptionError",
    "CredentialKeyUnavailableError",
    "EncryptedCredentialPayload",
    "_derive_fernet_key",
]
