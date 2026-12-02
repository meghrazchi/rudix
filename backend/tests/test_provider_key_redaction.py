"""Provider API keys never reach logs, audit rows, Sentry, or error bodies (1.1.0, R11-09)."""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel, SecretStr

from app.core import sentry
from app.core.errors import redact_validation_errors, register_exception_handlers
from app.core.logging import QueryCredentialRedactionFilter, _redact_sensitive_fields
from app.core.secret_patterns import redact_provider_keys
from app.domains.admin.services.audit_service import sanitize_metadata

pytestmark = pytest.mark.guardrails

OPENAI_KEY = "sk-proj-" + "A1b2C3d4" * 6
ANTHROPIC_KEY = "sk-ant-api03-" + "Zz9_Yy8-" * 6
GEMINI_KEY = "AIza" + "SyB1c2D3e4F5g6H7i8J9k0L1m2N3o4P5q6R"
KEYS = (OPENAI_KEY, ANTHROPIC_KEY, GEMINI_KEY)


@pytest.mark.parametrize(
    ("key", "masked"),
    [(OPENAI_KEY, "sk-***"), (ANTHROPIC_KEY, "sk-ant-***"), (GEMINI_KEY, "AIza***")],
)
def test_redact_provider_keys_masks_each_shape(key: str, masked: str) -> None:
    assert redact_provider_keys(f"Incorrect API key provided: {key}.") == (
        f"Incorrect API key provided: {masked}."
    )


@pytest.mark.parametrize(
    "text", ["sk-learn is a library", "task-1234567890abcdefghij", "AIzaShort"]
)
def test_redact_provider_keys_leaves_ordinary_text(text: str) -> None:
    assert redact_provider_keys(text) == text


def test_structlog_processor_masks_keys_in_free_text() -> None:
    event = _redact_sensitive_fields(
        None, "info", {"event": "x", "error": f"provider said {ANTHROPIC_KEY}", "count": 3}
    )
    assert ANTHROPIC_KEY not in str(event)
    assert event["error"] == "provider said sk-ant-***"
    assert event["count"] == 3


def test_stdlib_filter_masks_keys_in_messages() -> None:
    record = logging.LogRecord(
        "uvicorn.error", logging.ERROR, __file__, 1, "%s", (GEMINI_KEY,), None
    )
    assert QueryCredentialRedactionFilter().filter(record) is True
    assert GEMINI_KEY not in record.getMessage()


def test_audit_metadata_masks_keys_in_any_string() -> None:
    metadata = sanitize_metadata(
        {"provider": "openai", "note": f"failed with {OPENAI_KEY}", "nested": {"x": GEMINI_KEY}}
    )
    assert all(key not in str(metadata) for key in KEYS)
    assert metadata["provider"] == "openai"


def test_sentry_string_redaction_masks_keys() -> None:
    assert OPENAI_KEY not in sentry._redact_string(f"boom {OPENAI_KEY}")


def test_validation_errors_mask_secret_fields_bodies_and_key_shapes() -> None:
    errors = [
        {"loc": ("body", "api_key"), "msg": "too short", "input": "sk-abc"},
        {
            "loc": ("body", "label"),
            "msg": "missing",
            "input": {"api_key": "x", "nested": [OPENAI_KEY]},
        },
        {"loc": ("body", "base_url"), "msg": "bad", "input": f"https://h/{GEMINI_KEY}"},
        {"loc": ("body", "count"), "msg": "int", "input": 7},
        {"loc": ("query", "limit"), "msg": "no input"},
        "not-a-dict",
    ]
    redacted = redact_validation_errors(errors)
    assert redacted[0]["input"] == "***"
    assert redacted[1]["input"] == {"api_key": "***", "nested": ["sk-***"]}
    assert redacted[2]["input"] == "https://h/AIza***"
    assert redacted[3]["input"] == 7
    assert redacted[4] == errors[4]
    assert redacted[5] == "not-a-dict"


class _KeyBody(BaseModel):
    api_key: SecretStr
    label: str


def test_validation_error_response_never_echoes_the_key() -> None:
    app = FastAPI()
    register_exception_handlers(app)

    @app.post("/keys")
    async def create(body: _KeyBody) -> dict[str, str]:
        return {"label": body.label}

    client = TestClient(app)
    missing_label = client.post("/keys", json={"api_key": OPENAI_KEY})
    assert missing_label.status_code == 422
    assert OPENAI_KEY not in missing_label.text
    wrong_type = client.post("/keys", json={"api_key": 5, "label": "x"})
    assert wrong_type.status_code == 422
    assert '"input":"***"' in wrong_type.text.replace(" ", "")
