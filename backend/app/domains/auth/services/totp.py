"""Time-based one-time passwords (RFC 6238 over RFC 4226), standard library only (R09-02).

SHA-1, 6 digits, 30-second steps: the parameters every authenticator app supports. Secrets
are 20 random bytes encoded as base32 without padding. :func:`verify` accepts codes within
``window`` steps of now and refuses any step at or before ``last_used_step`` (replay).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import datetime
from urllib.parse import quote, urlencode

SECRET_BYTES = 20
DIGITS = 6
PERIOD_SECONDS = 30
ALGORITHM = "SHA1"


def generate_secret() -> str:
    """A new base32 secret (no ``=`` padding), as authenticator apps expect it."""
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode("ascii").rstrip("=")


def _secret_bytes(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    padding = "=" * (-len(cleaned) % 8)
    return base64.b32decode(cleaned + padding, casefold=True)


def otpauth_uri(issuer: str, account_email: str, secret: str) -> str:
    """``otpauth://totp/Issuer:account?secret=...&issuer=...`` (Key Uri Format)."""
    label = f"{quote(issuer, safe='')}:{quote(account_email, safe='@')}"
    query = urlencode(
        {
            "secret": secret,
            "issuer": issuer,
            "algorithm": ALGORITHM,
            "digits": DIGITS,
            "period": PERIOD_SECONDS,
        },
        quote_via=quote,
    )
    return f"otpauth://totp/{label}?{query}"


def time_step(now: datetime) -> int:
    return int(now.timestamp()) // PERIOD_SECONDS


def hotp(key: bytes, counter: int, *, digits: int = DIGITS) -> str:
    """RFC 4226 HOTP value for ``counter`` with HMAC-SHA-1 and dynamic truncation."""
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def code_at(secret: str, step: int) -> str:
    return hotp(_secret_bytes(secret), step)


def _normalize_code(code: str) -> str | None:
    cleaned = code.strip().replace(" ", "").replace("-", "")
    if len(cleaned) != DIGITS or not cleaned.isdigit():
        return None
    return cleaned


def verify(
    secret: str,
    code: str,
    *,
    now: datetime,
    window: int,
    last_used_step: int | None,
) -> int | None:
    """Return the matched time step, or ``None`` for a wrong, malformed, or replayed code."""
    candidate = _normalize_code(code)
    if candidate is None:
        return None
    key = _secret_bytes(secret)
    current = time_step(now)
    matched: int | None = None
    # Check every step in the window (no early exit) so timing does not reveal the offset.
    for offset in range(-window, window + 1):
        step = current + offset
        if step < 0:
            continue
        if hmac.compare_digest(hotp(key, step), candidate) and matched is None:
            matched = step
    if matched is None:
        return None
    if last_used_step is not None and matched <= last_used_step:
        return None
    return matched
