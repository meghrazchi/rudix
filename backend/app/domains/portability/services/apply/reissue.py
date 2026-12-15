"""Fresh values for REISSUE columns (R17-07).

Secrets never travel. Every reissued column gets a value nobody knows: a random token, or the
SHA-256 of a random secret for hash columns. The value fits the column length and is unique,
so unique indexes hold. The row's status override already marks it unusable.
"""

from __future__ import annotations

import hashlib
import secrets
from typing import Any

from sqlalchemy import Column


def _length(column: Column[Any]) -> int:
    return int(getattr(column.type, "length", None) or 64)


def fresh_value(table: str, column: Column[Any]) -> str:
    name = column.name
    length = _length(column)
    if table == "users" and name == "external_auth_id":
        return f"manual:{secrets.token_hex(16)}"[:length]
    if name.endswith("_hash") and length >= 64:
        return hashlib.sha256(secrets.token_bytes(32)).hexdigest()
    return secrets.token_urlsafe(max(8, length))[:length]
