"""Parsing of the model credential key ring (no settings import, safe for validators)."""

from __future__ import annotations


def parse_key_ring(raw: str | None) -> list[tuple[str, str]]:
    """Parse ``key_id:fernet_key,key_id:fernet_key``; the first entry is the active key.

    Raises ``ValueError`` with a message that never contains key material.
    """
    entries: list[tuple[str, str]] = []
    for part in (raw or "").split(","):
        item = part.strip()
        if not item:
            continue
        key_id, sep, secret = item.partition(":")
        key_id, secret = key_id.strip(), secret.strip()
        if not sep or not key_id or not secret:
            raise ValueError("key ring entries must look like key_id:key")
        if any(key_id == existing for existing, _ in entries):
            raise ValueError("key ring contains a duplicate key id")
        entries.append((key_id, secret))
    return entries
