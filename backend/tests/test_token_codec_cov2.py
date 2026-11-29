"""Coverage round 2 for the app token codec (validation of hand-forged tokens)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from app.auth import token_codec as tc
from app.auth.errors import AuthenticationError
from app.core.config import settings


def _forge(
    payload: dict[str, Any] | None = None,
    header: dict[str, Any] | None = None,
    *,
    raw_payload: bytes | None = None,
    raw_header: bytes | None = None,
) -> str:
    now = int(datetime.now(UTC).timestamp())
    body = {
        "sub": "user-1",
        "iss": settings.app_auth_issuer,
        "aud": settings.app_auth_audience,
        "iat": now,
        "exp": now + 600,
        "token_use": "access",
        "jti": "jti-1",
        "session_id": "session-1",
        **(payload or {}),
    }
    encoded_header = tc._b64url_encode(
        raw_header
        if raw_header is not None
        else json.dumps(header or {"alg": "HS256", "typ": "JWT"}).encode()
    )
    encoded_payload = tc._b64url_encode(
        raw_payload if raw_payload is not None else json.dumps(body).encode()
    )
    signing_input = f"{encoded_header}.{encoded_payload}"
    return f"{signing_input}.{tc._sign(signing_input, tc._secret_value())}"


def _without(key: str) -> str:
    now = int(datetime.now(UTC).timestamp())
    payload: dict[str, Any] = {
        "sub": "user-1",
        "iss": settings.app_auth_issuer,
        "aud": settings.app_auth_audience,
        "exp": now + 600,
        "token_use": "access",
        "jti": "jti-1",
        "session_id": "session-1",
    }
    payload.pop(key)
    return _forge(raw_payload=json.dumps(payload).encode())


def test_valid_forged_token_decodes() -> None:
    claims = tc.decode_app_access_token(_forge())
    assert claims["sub"] == "user-1"
    assert claims["token_use"] == "access"


def test_create_tokens_require_a_subject() -> None:
    with pytest.raises(ValueError, match="subject is required"):
        tc.create_app_access_token(subject="  ")
    with pytest.raises(ValueError, match="subject is required"):
        tc.create_app_refresh_token()
    access = tc.create_app_access_token(user_id="u-1", roles=["admin", "member"])
    assert tc.decode_app_access_token(access)["role"] == "admin"
    refresh = tc.create_app_refresh_token(user_id="u-1", role="viewer", organization_id="org-1")
    claims = tc.decode_app_refresh_token(refresh)
    assert claims["role"] == "viewer"
    assert claims["org_id"] == "org-1"


@pytest.mark.parametrize(
    ("token", "message"),
    [
        (lambda: "only.two", "Invalid token format"),
        (lambda: _forge(raw_header=b"not json"), "Invalid token payload"),
        (lambda: _forge(raw_payload=b"\xff\xfe"), "Invalid token payload"),
        (lambda: _forge(raw_payload=b'["list"]'), "Invalid token payload"),
        (lambda: _forge(raw_header=b'"text"'), "Invalid token payload"),
        (lambda: _forge(header={"alg": "none", "typ": "JWT"}), "Unsupported token header"),
        (lambda: _forge(header={"alg": "HS256", "typ": "X"}), "Unsupported token header"),
        (lambda: _forge({"iss": "someone-else"}), "Invalid token issuer"),
        (lambda: _forge({"aud": "other-audience"}), "Invalid token audience"),
        (lambda: _forge({"sub": "  "}), "Token subject is missing"),
        (lambda: _forge({"sub": 5}), "Token subject is missing"),
        (lambda: _forge({"exp": "soon"}), "Token expiration is invalid"),
        (lambda: _forge({"exp": 1}), "Token has expired"),
        (lambda: _forge({"token_use": "refresh"}), "Invalid token type"),
        (lambda: _forge({"session_id": " "}), "Token session is missing"),
        (lambda: _forge({"jti": 3}), "Token identifier is missing"),
    ],
)
def test_decode_rejects_malformed_tokens(token: Callable[[], str], message: str) -> None:
    with pytest.raises(AuthenticationError, match=message):
        tc.decode_app_access_token(token())


def test_tampered_signature_is_rejected() -> None:
    token = _forge()
    head, payload, _ = token.split(".")
    with pytest.raises(AuthenticationError, match="Invalid token signature"):
        tc.decode_app_access_token(f"{head}.{payload}.AAAA")


def test_missing_token_use_is_tolerated_only_for_access_tokens() -> None:
    legacy = _without("token_use")
    assert tc.decode_app_access_token(legacy)["sub"] == "user-1"
    with pytest.raises(AuthenticationError, match="Invalid token type"):
        tc.decode_app_refresh_token(legacy)


def test_missing_session_or_identifier_claims_are_rejected() -> None:
    with pytest.raises(AuthenticationError, match="Token session is missing"):
        tc.decode_app_access_token(_without("session_id"))
    with pytest.raises(AuthenticationError, match="Token identifier is missing"):
        tc.decode_app_access_token(_without("jti"))
