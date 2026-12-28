"""Rate limiting, client identification and failure mapping of the public contact route."""

import hashlib
import os
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.core.config import RateLimitRedisFailureMode, Settings, settings
from app.interfaces.http import public_contact as contact


def _request(
    *, headers: dict[str, str] | None = None, host: str | None = "10.0.0.5", state_id: Any = None
) -> Any:
    return SimpleNamespace(
        headers=headers or {},
        client=SimpleNamespace(host=host) if host is not None else None,
        state=SimpleNamespace(request_id=state_id) if state_id is not None else SimpleNamespace(),
    )


def test_request_id_prefers_state_then_trimmed_header() -> None:
    assert contact._request_id(_request(state_id="from-state")) == "from-state"
    assert contact._request_id(_request(headers={"x-request-id": "  hdr  "})) == "hdr"
    assert contact._request_id(_request(state_id="  ", headers={"x-request-id": "h"})) == "h"
    assert contact._request_id(_request()) is None


def test_client_ip_uses_first_forwarded_address_then_socket_peer() -> None:
    forwarded = _request(headers={"x-forwarded-for": " 203.0.113.9 , 10.1.1.1"})
    assert contact._client_ip(forwarded) == "203.0.113.9"
    empty_forward = _request(headers={"x-forwarded-for": " , 10.1.1.1"}, host="10.0.0.5")
    assert contact._client_ip(empty_forward) == "10.0.0.5"
    assert contact._client_ip(_request(host=None)) is None
    assert len(contact._client_ip(_request(headers={"x-forwarded-for": "x" * 300})) or "") == 128


def test_rate_limit_key_is_a_hash_not_the_raw_ip() -> None:
    key = contact._client_rate_limit_key(_request(host="198.51.100.7"))
    digest = hashlib.sha256(b"198.51.100.7").hexdigest()
    assert key == f"rate_limit:v2:{{contact:{digest}}}:contact"
    assert "198.51.100.7" not in key
    unknown = contact._client_rate_limit_key(_request(host=None))
    assert hashlib.sha256(b"unknown").hexdigest() in unknown


def test_rate_limit_response_carries_retry_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rate_limit_contact_requests", 3)
    exc = contact._rate_limit_response(retry_after=42, remaining=-5)
    assert exc.status_code == 429
    assert exc.detail["code"] == "rate_limit_exceeded"
    assert exc.detail["retry_after_seconds"] == 42
    assert exc.headers is not None
    assert exc.headers["Retry-After"] == "42"
    assert exc.headers["X-RateLimit-Limit"] == "3"
    assert exc.headers["X-RateLimit-Remaining"] == "0"
    assert int(exc.headers["X-RateLimit-Reset"]) > 0


@pytest.fixture
def active_limiter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Settings, "is_rate_limit_active", property(lambda self: True))


@pytest.mark.asyncio
async def test_rate_limit_is_skipped_when_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Settings, "is_rate_limit_active", property(lambda self: False))
    monkeypatch.setattr(contact.redis_module, "redis_client", None)
    assert await contact._enforce_public_contact_rate_limit(_request()) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "expect_block"),
    [(RateLimitRedisFailureMode.closed, True), (RateLimitRedisFailureMode.open, False)],
)
async def test_rate_limit_without_redis_follows_failure_mode(
    monkeypatch: pytest.MonkeyPatch,
    active_limiter: None,
    mode: RateLimitRedisFailureMode,
    expect_block: bool,
) -> None:
    monkeypatch.setattr(contact.redis_module, "redis_client", None)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", mode)
    if expect_block:
        with pytest.raises(HTTPException) as exc:
            await contact._enforce_public_contact_rate_limit(_request())
        assert exc.value.status_code == 503
        assert exc.value.detail["code"] == "rate_limiter_unavailable"
    else:
        assert await contact._enforce_public_contact_rate_limit(_request()) is None


@pytest.mark.asyncio
async def test_rate_limit_blocks_with_429_when_window_is_exhausted(
    monkeypatch: pytest.MonkeyPatch, active_limiter: None
) -> None:
    seen: dict[str, Any] = {}

    async def _check(redis: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return SimpleNamespace(allowed=False, retry_after_seconds=17, remaining=0)

    monkeypatch.setattr(contact.redis_module, "redis_client", object())
    monkeypatch.setattr(contact.sliding_window, "check", _check)
    monkeypatch.setattr(settings, "rate_limit_contact_requests", 2)
    with pytest.raises(HTTPException) as exc:
        await contact._enforce_public_contact_rate_limit(_request())
    assert exc.value.status_code == 429
    assert exc.value.headers is not None and exc.value.headers["Retry-After"] == "17"
    assert seen["user_limit"] == 2
    assert seen["user_key"].startswith("rate_limit:v2:{contact:")


@pytest.mark.asyncio
async def test_rate_limit_allows_request_inside_the_window(
    monkeypatch: pytest.MonkeyPatch, active_limiter: None
) -> None:
    async def _check(redis: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(allowed=True, retry_after_seconds=0, remaining=1)

    monkeypatch.setattr(contact.redis_module, "redis_client", object())
    monkeypatch.setattr(contact.sliding_window, "check", _check)
    assert await contact._enforce_public_contact_rate_limit(_request()) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "expect_block"),
    [(RateLimitRedisFailureMode.closed, True), (RateLimitRedisFailureMode.open, False)],
)
async def test_rate_limit_backend_error_follows_failure_mode(
    monkeypatch: pytest.MonkeyPatch,
    active_limiter: None,
    mode: RateLimitRedisFailureMode,
    expect_block: bool,
) -> None:
    async def _check(redis: Any, **kwargs: Any) -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr(contact.redis_module, "redis_client", object())
    monkeypatch.setattr(contact.sliding_window, "check", _check)
    monkeypatch.setattr(settings, "rate_limit_redis_failure_mode", mode)
    if expect_block:
        with pytest.raises(HTTPException) as exc:
            await contact._enforce_public_contact_rate_limit(_request())
        assert exc.value.status_code == 503
        assert "redis" not in str(exc.value.detail).lower()
    else:
        assert await contact._enforce_public_contact_rate_limit(_request()) is None


class _FakeDb:
    def __init__(self) -> None:
        self.committed = False
        self.refreshed: list[Any] = []

    async def commit(self) -> None:
        self.committed = True

    async def refresh(self, obj: Any) -> None:
        self.refreshed.append(obj)


class _FakeService:
    def __init__(self, failure_reason: str | None) -> None:
        self.failure_reason = failure_reason
        self.kwargs: dict[str, Any] = {}

    async def submit(self, db: Any, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        return SimpleNamespace(
            submission=SimpleNamespace(id="sub-1"),
            sent=self.failure_reason is None,
            failure_reason=self.failure_reason,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("reason", "status_code", "detail"),
    [
        ("not_configured", 503, "Contact email delivery is not configured"),
        ("send_failed", 502, "Contact email delivery failed"),
    ],
)
async def test_delivery_failures_are_persisted_then_reported_safely(
    monkeypatch: pytest.MonkeyPatch, reason: str, status_code: int, detail: str
) -> None:
    service = _FakeService(reason)
    db = _FakeDb()
    monkeypatch.setattr(contact, "_service", service)
    with pytest.raises(HTTPException) as exc:
        await contact.create_contact_submission(
            payload=SimpleNamespace(),  # type: ignore[arg-type]
            request=_request(headers={"user-agent": "ua", "x-request-id": "rid"}),
            _=None,
            db_session=db,  # type: ignore[arg-type]
        )
    assert (exc.value.status_code, exc.value.detail) == (status_code, detail)
    assert db.committed is True
    assert service.kwargs["request_id"] == "rid"
    assert service.kwargs["ip_address"] == "10.0.0.5"
    assert service.kwargs["user_agent"] == "ua"


@pytest.mark.asyncio
async def test_successful_submission_returns_sent_status(monkeypatch: pytest.MonkeyPatch) -> None:
    db = _FakeDb()
    monkeypatch.setattr(contact, "_service", _FakeService(None))
    response = await contact.create_contact_submission(
        payload=SimpleNamespace(),  # type: ignore[arg-type]
        request=_request(),
        _=None,
        db_session=db,  # type: ignore[arg-type]
    )
    assert response.submission_id == "sub-1"
    assert response.email_status == "sent"
    assert len(db.refreshed) == 1
