import os
from contextlib import contextmanager
from typing import Any

import pytest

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

from app.core import sentry as sentry_module
from app.core.config import Environment


def test_sensitive_and_content_key_detection() -> None:
    assert sentry_module._is_sensitive_key("Authorization")
    assert sentry_module._is_sensitive_key("x-api-key")
    assert sentry_module._is_sensitive_key("storage-secret-key")
    assert sentry_module._is_sensitive_key("user_token")
    assert not sentry_module._is_sensitive_key("username")
    assert sentry_module._is_document_content_key("Chunk-Text")
    assert not sentry_module._is_document_content_key("status")


def test_redact_string_masks_inline_secrets_and_bearer_tokens() -> None:
    out = sentry_module._redact_string("failed api_key=abc123, Authorization: Bearer xyz.123")
    assert "abc123" not in out and "xyz.123" not in out
    assert "api_key=***" in out and "Bearer ***" in out
    assert sentry_module._redact_string("plain message") == "plain message"


def test_sanitize_value_branches() -> None:
    sv = sentry_module._sanitize_value
    assert sv(key="x", value=None) is None
    assert sv(key="password", value="hunter2") == "***"
    assert sv(key="prompt", value="tell me secrets") == "<redacted:prompt>"
    assert sv(key="content", value="   ") == "   "
    assert sv(key="note", value="token=abc") == "token=***"
    nested = {"id": 1, "answer": "x", "api-key": "k"}
    assert sv(key="meta", value=nested) is nested
    assert nested == {"id": 1, "answer": "<redacted:answer>", "api-key": "***"}
    items = ["secret=1", {"text": "t"}, 3]
    assert sv(key="items", value=items) == ["secret=***", {"text": "<redacted:text>"}, 3]
    assert sv(key="count", value=7) == 7


def test_redact_event_covers_all_sections() -> None:
    event: dict[str, Any] = {
        "request": {
            "headers": {"Authorization": "Bearer abc", "Cookie": "s=1", "Accept": "json"},
            "data": {"question": "what is x"},
            "url": "http://x",
        },
        "user": {"id": "u1", "api_key": "k"},
        "contexts": {"doc": {"content": "body"}},
        "tags": {"refresh_token": "t", "runtime": "api"},
        "extra": {"question": "q?", "n": 2},
        "breadcrumbs": {
            "values": [
                {"message": "password=p", "data": {"secret": "s", "ok": 1}},
                "junk",
                {"message": 5, "data": "nope"},
            ]
        },
        "message": "token=abc happened",
        "exception": {"values": [{"value": "api_key=zzz", "type": "ValueError"}]},
    }
    out = sentry_module._redact_event(event)  # type: ignore[arg-type]
    assert out["request"]["headers"]["Authorization"] == "***"
    assert out["request"]["headers"]["Cookie"] == "***"
    assert out["request"]["headers"]["Accept"] == "json"
    assert out["request"]["data"] == "<redacted:request_data>"
    assert out["user"] == {"id": "u1", "api_key": "***"}
    assert out["contexts"]["doc"]["content"] == "<redacted:content>"
    assert out["tags"] == {"refresh_token": "***", "runtime": "api"}
    assert out["extra"] == {"question": "<redacted:question>", "n": 2}
    crumbs = out["breadcrumbs"]["values"]
    assert crumbs[0]["message"] == "password=***" and crumbs[0]["data"]["secret"] == "***"
    assert crumbs[0]["data"]["ok"] == 1 and crumbs[1] == "junk"
    assert out["message"] == "token=*** happened"
    assert "zzz" not in str(out["exception"])


def test_before_send_and_breadcrumb_hooks_redact() -> None:
    sent = sentry_module._before_send({"message": "secret=abc"}, {})  # type: ignore[arg-type]
    assert sent == {"message": "secret=***"}
    crumb = sentry_module._before_breadcrumb(
        {"message": "Bearer tok", "data": {"token": "t", "n": 1}}, {}
    )
    assert crumb == {"message": "Bearer ***", "data": {"token": "***", "n": 1}}
    assert sentry_module._before_breadcrumb({"category": "x"}, {}) == {"category": "x"}


def test_resolve_sample_rates_defaults_and_overrides() -> None:
    resolve = sentry_module.resolve_sentry_sample_rates
    assert resolve(
        environment=Environment.production,
        error_sample_rate=None,
        traces_sample_rate=None,
        profiles_sample_rate=None,
    ) == (1.0, 0.2, 0.0)
    assert resolve(
        environment=Environment.staging,
        error_sample_rate=0.5,
        traces_sample_rate=None,
        profiles_sample_rate=0.1,
    ) == (0.5, 0.2, 0.1)
    assert resolve(
        environment=Environment.development,
        error_sample_rate=None,
        traces_sample_rate=None,
        profiles_sample_rate=None,
    ) == (1.0, 1.0, 0.0)
    assert resolve(
        environment=Environment.production,
        error_sample_rate=0.0,
        traces_sample_rate=0.0,
        profiles_sample_rate=None,
    ) == (0.0, 0.0, 0.0)


class _FakeScope:
    def __init__(self) -> None:
        self.tags: dict[str, str] = {}
        self.user: Any = "unset"

    def set_tag(self, key: str, value: str) -> None:
        self.tags[key] = value

    def set_user(self, value: Any) -> None:
        self.user = value


class _FakeSdk:
    def __init__(self, active: bool) -> None:
        self.active = active
        self.scopes: list[_FakeScope] = []
        self.captured: list[Any] = []

    def get_client(self) -> Any:
        active = self.active
        return type("C", (), {"is_active": lambda self: active})()

    @contextmanager
    def _scope(self) -> Any:
        scope = _FakeScope()
        self.scopes.append(scope)
        yield scope

    def configure_scope(self) -> Any:
        return self._scope()

    def push_scope(self) -> Any:
        return self._scope()

    def capture_exception(self, exc: Exception) -> str:
        self.captured.append(exc)
        return "evt-1"

    def capture_message(self, message: str, level: str) -> str:
        self.captured.append((message, level))
        return "evt-2"


@pytest.fixture
def fake_sdk(monkeypatch: pytest.MonkeyPatch) -> _FakeSdk:
    sdk = _FakeSdk(active=True)
    monkeypatch.setattr(sentry_module, "sentry_sdk", sdk)
    return sdk


def test_bind_context_sets_tags_and_user(fake_sdk: _FakeSdk) -> None:
    sentry_module.bind_sentry_context(
        runtime="worker", request_id="r1", user_id="u1", task_name="t", task_id="id1"
    )
    scope = fake_sdk.scopes[0]
    assert scope.tags == {
        "runtime": "worker",
        "request_id": "r1",
        "organization_id": "none",
        "task_name": "t",
        "task_id": "id1",
    }
    assert scope.user == {"id": "u1"}
    sentry_module.bind_sentry_context(runtime="api")
    assert fake_sdk.scopes[1].user is None
    assert "task_name" not in fake_sdk.scopes[1].tags


def test_capture_exception_and_test_event(fake_sdk: _FakeSdk) -> None:
    exc = RuntimeError("x")
    assert (
        sentry_module.capture_sentry_exception(exc, runtime="api", organization_id="o1") == "evt-1"
    )
    assert fake_sdk.captured == [exc]
    assert fake_sdk.scopes[0].tags["organization_id"] == "o1"
    assert sentry_module.capture_sentry_test_event() == "evt-2"
    assert fake_sdk.captured[-1] == ("rudix.sentry.test_event", "info")
    assert fake_sdk.scopes[-1].tags["event_type"] == "manual_test"


def test_noops_when_sdk_inactive(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = _FakeSdk(active=False)
    monkeypatch.setattr(sentry_module, "sentry_sdk", sdk)
    sentry_module.bind_sentry_context(runtime="api", user_id="u")
    assert sentry_module.capture_sentry_exception(ValueError("x"), runtime="api") is None
    assert sentry_module.capture_sentry_test_event() is None
    assert sdk.scopes == [] and sdk.captured == []
