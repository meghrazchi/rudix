from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.auth.errors import AuthenticationError
from app.auth.providers import jwt_jwks_provider as mod
from app.auth.providers.jwt_jwks_provider import JwtJwksAuthProvider
from tests.test_jwt_jwks_provider_cov import _decode, _material, _token, clerk

__all__ = ["clerk"]


@pytest.mark.asyncio
async def test_concurrent_refreshes_fetch_the_key_set_once(
    monkeypatch: pytest.MonkeyPatch, clerk: None
) -> None:
    _, jwk = _material("k1")
    provider = JwtJwksAuthProvider()
    release = asyncio.Event()
    fetches = 0

    async def slow_fetch(url: str) -> dict[str, Any]:
        nonlocal fetches
        fetches += 1
        await release.wait()
        return {"keys": [jwk]}

    monkeypatch.setattr(provider, "_fetch_jwks", slow_fetch)
    first = asyncio.create_task(provider._refresh_jwks(jwks_url="u", force=False))
    second = asyncio.create_task(provider._refresh_jwks(jwks_url="u", force=False))
    await asyncio.sleep(0.05)  # both are past the unlocked cache check; one holds the lock
    release.set()
    await asyncio.gather(first, second)
    assert fetches == 1
    assert provider._is_cache_valid() is True
    assert set(provider._jwks_by_kid) == {"k1"}


@pytest.mark.asyncio
async def test_tokens_that_are_not_yet_valid_are_rejected_as_invalid(
    monkeypatch: pytest.MonkeyPatch, clerk: None
) -> None:
    key, jwk = _material("k1")
    not_before = int((datetime.now(UTC) + timedelta(hours=1)).timestamp())
    with pytest.raises(AuthenticationError, match=r"^Invalid token$"):
        await _decode(monkeypatch, _token(key, nbf=not_before), jwk)


@pytest.mark.asyncio
async def test_non_object_claims_are_rejected(monkeypatch: pytest.MonkeyPatch, clerk: None) -> None:
    key, jwk = _material("k1")
    monkeypatch.setattr(mod.jwt, "decode", lambda *a, **k: ["not", "a", "dict"])
    with pytest.raises(AuthenticationError, match="Invalid token payload"):
        await _decode(monkeypatch, _token(key), jwk)
