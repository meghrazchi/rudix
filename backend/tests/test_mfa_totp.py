"""TOTP primitives (R09-02): RFC 6238 Appendix B vectors, window, replay, URI format."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlparse

import pytest

from app.domains.auth.services import totp

# RFC 6238 Appendix B, SHA-1 seed "12345678901234567890"; the 8-digit values truncated to 6.
RFC_SECRET = base64.b32encode(b"12345678901234567890").decode("ascii")
RFC_VECTORS = [
    (59, "287082"),
    (1111111109, "081804"),
    (1111111111, "050471"),
    (1234567890, "005924"),
    (2000000000, "279037"),
    (20000000000, "353130"),
]


def _at(seconds: int) -> datetime:
    return datetime.fromtimestamp(seconds, tz=UTC)


@pytest.mark.parametrize(("seconds", "expected"), RFC_VECTORS)
def test_rfc6238_vectors(seconds: int, expected: str) -> None:
    assert totp.code_at(RFC_SECRET, totp.time_step(_at(seconds))) == expected
    step = totp.verify(RFC_SECRET, expected, now=_at(seconds), window=0, last_used_step=None)
    assert step == seconds // 30


def test_generate_secret_is_20_bytes_base32_without_padding() -> None:
    secret = totp.generate_secret()
    assert "=" not in secret
    assert len(secret) == 32
    assert len(base64.b32decode(secret)) == 20
    assert totp.generate_secret() != secret


def test_window_accepts_adjacent_steps_only() -> None:
    now = _at(1111111111)
    step = totp.time_step(now)
    previous = totp.code_at(RFC_SECRET, step - 1)
    next_code = totp.code_at(RFC_SECRET, step + 1)
    two_back = totp.code_at(RFC_SECRET, step - 2)
    assert totp.verify(RFC_SECRET, previous, now=now, window=1, last_used_step=None) == step - 1
    assert totp.verify(RFC_SECRET, next_code, now=now, window=1, last_used_step=None) == step + 1
    assert totp.verify(RFC_SECRET, previous, now=now, window=0, last_used_step=None) is None
    assert totp.verify(RFC_SECRET, two_back, now=now, window=1, last_used_step=None) is None
    assert totp.verify(RFC_SECRET, two_back, now=now, window=2, last_used_step=None) == step - 2


def test_replay_of_the_same_or_earlier_step_is_rejected() -> None:
    now = _at(1234567890)
    step = totp.time_step(now)
    code = totp.code_at(RFC_SECRET, step)
    assert totp.verify(RFC_SECRET, code, now=now, window=1, last_used_step=step) is None
    assert totp.verify(RFC_SECRET, code, now=now, window=1, last_used_step=step + 1) is None
    assert totp.verify(RFC_SECRET, code, now=now, window=1, last_used_step=step - 1) == step


@pytest.mark.parametrize("code", ["", "12345", "1234567", "abcdef", "12 34 5x"])
def test_malformed_codes_are_rejected(code: str) -> None:
    assert totp.verify(RFC_SECRET, code, now=_at(59), window=1, last_used_step=None) is None


def test_code_with_spaces_is_normalised() -> None:
    assert totp.verify(RFC_SECRET, "287 082", now=_at(59), window=0, last_used_step=None) == 1


def test_negative_steps_are_skipped_near_epoch() -> None:
    code = totp.code_at(RFC_SECRET, 0)
    assert totp.verify(RFC_SECRET, code, now=_at(1), window=2, last_used_step=None) == 0


def test_otpauth_uri_key_uri_format() -> None:
    uri = totp.otpauth_uri("Rudix Cloud", "a.user+mfa@example.com", "JBSWY3DPEHPK3PXP")
    parsed = urlparse(uri)
    assert parsed.scheme == "otpauth"
    assert parsed.netloc == "totp"
    assert parsed.path == "/Rudix%20Cloud:a.user%2Bmfa@example.com"
    query = parse_qs(parsed.query)
    assert query["secret"] == ["JBSWY3DPEHPK3PXP"]
    assert query["issuer"] == ["Rudix Cloud"]
    assert query["digits"] == ["6"]
    assert query["period"] == ["30"]
    assert query["algorithm"] == ["SHA1"]
