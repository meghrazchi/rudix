from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.domains.webhooks.schemas.webhooks import CreateWebhookRequest, UpdateWebhookRequest
from app.models.webhook import WEBHOOK_EVENT_TYPES

URL = "https://hooks.example.com/in"
EVENT = sorted(WEBHOOK_EVENT_TYPES)[0]


def create(**kw: Any) -> CreateWebhookRequest:
    return CreateWebhookRequest(**{"name": "n", "url": URL, **kw})


def test_create_normalises_inputs() -> None:
    req = create(name="  hook  ", event_types=[EVENT, EVENT])
    assert req.name == "hook"
    assert req.event_types == [EVENT]
    assert req.retry_policy == {"max_attempts": 5, "backoff_seconds": 60}
    assert create(retry_policy={"max_attempts": 2}).retry_policy == {
        "max_attempts": 2,
        "backoff_seconds": 60,
    }


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "   "}, "name must not be blank"),
        ({"url": "http://127.0.0.1/x"}, "must not target a private or loopback"),
        ({"url": "ftp://example.com/x"}, "must not target a private or loopback"),
        ({"event_types": ["nope"]}, "unknown event types"),
        ({"retry_policy": {"max_attempts": 0}}, "max_attempts must be an integer"),
        ({"retry_policy": {"max_attempts": "3"}}, "max_attempts must be an integer"),
        ({"retry_policy": {"backoff_seconds": 3601}}, "backoff_seconds must be an integer"),
        ({"retry_policy": {"backoff_seconds": 1.5}}, "backoff_seconds must be an integer"),
    ],
)
def test_create_rejects_invalid(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        create(**kwargs)


def test_update_accepts_none_and_normalises() -> None:
    empty = UpdateWebhookRequest()
    explicit = UpdateWebhookRequest(
        name=None, url=None, event_types=None, status=None, retry_policy=None
    )
    assert explicit.model_dump() == empty.model_dump()
    assert empty.name is None and empty.url is None
    assert empty.event_types is None and empty.status is None and empty.retry_policy is None
    req = UpdateWebhookRequest(
        name=" x ",
        url=URL,
        event_types=[EVENT, EVENT],
        status="disabled",
        retry_policy={"max_attempts": 10, "backoff_seconds": 3600},
    )
    assert req.name == "x"
    assert req.event_types == [EVENT]
    assert req.status == "disabled"
    assert req.retry_policy == {"max_attempts": 10, "backoff_seconds": 3600}
    assert UpdateWebhookRequest(status="active").status == "active"
    assert UpdateWebhookRequest(retry_policy={}).retry_policy == {
        "max_attempts": 5,
        "backoff_seconds": 60,
    }


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "   "}, "name must not be blank"),
        ({"url": "http://169.254.169.254/"}, "must not target a private or loopback"),
        ({"event_types": ["nope"]}, "unknown event types"),
        ({"status": "paused"}, "status must be"),
        ({"retry_policy": {"max_attempts": 11}}, "max_attempts must be an integer"),
        ({"retry_policy": {"backoff_seconds": 0}}, "backoff_seconds must be an integer"),
    ],
)
def test_update_rejects_invalid(kwargs: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        UpdateWebhookRequest(**kwargs)
