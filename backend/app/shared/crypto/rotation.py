"""Re-encryption of stored credentials under the active key (R11-01).

Operates on any row exposing ``encrypted_secret``, ``encryption_key_id``,
``encryption_algorithm`` and ``secret_fingerprint``. Idempotent: rows already under the active
key are skipped. Only counts are returned; secrets and ciphertext never leave this module.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.shared.crypto.credential_cipher import CredentialCipher, CredentialEncryptionError


@dataclass
class RotationCounts:
    rotated: int = 0
    skipped: int = 0
    failed: int = 0

    def add(self, other: RotationCounts) -> None:
        self.rotated += other.rotated
        self.skipped += other.skipped
        self.failed += other.failed


def rotate_rows(rows: Iterable[Any], cipher: CredentialCipher) -> RotationCounts:
    """Re-encrypt rows under ``cipher.key_id``; a row that cannot be decrypted counts as failed."""
    counts = RotationCounts()
    for row in rows:
        if row.encryption_key_id == cipher.key_id:
            counts.skipped += 1
            continue
        try:
            cleartext = cipher.decrypt(row.encrypted_secret, key_id=row.encryption_key_id)
        except CredentialEncryptionError:
            counts.failed += 1
            continue
        payload = cipher.encrypt(cleartext)
        row.encrypted_secret = payload.ciphertext
        row.encryption_key_id = payload.key_id
        row.encryption_algorithm = payload.algorithm
        row.secret_fingerprint = payload.fingerprint
        counts.rotated += 1
    return counts
