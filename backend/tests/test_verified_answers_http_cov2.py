from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.interfaces.http import verified_answers as va_http

pytest_plugins = ["tests.cov_http_helpers"]

BASE = "/api/v1/verified-answers"


def _answer(**kw: object) -> object:
    base = {"expiry_date": None, "review_date": None, "status": "published"}
    base.update(kw)
    return SimpleNamespace(**base)


def test_staleness_rules() -> None:
    today = datetime.now(UTC).date()
    yesterday, tomorrow = today - timedelta(days=1), today + timedelta(days=1)
    assert va_http._is_stale(_answer()) is False  # type: ignore[arg-type]
    assert va_http._is_stale(_answer(expiry_date=yesterday)) is True  # type: ignore[arg-type]
    assert va_http._is_stale(_answer(expiry_date=tomorrow)) is False  # type: ignore[arg-type]
    # an overdue review only makes a *published* card stale
    assert va_http._is_stale(_answer(review_date=yesterday)) is True  # type: ignore[arg-type]
    assert va_http._is_stale(_answer(review_date=yesterday, status="draft")) is False  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_malformed_collection_id_is_a_404_on_every_write_path(client, member_h) -> None:
    body = {"title": "T", "question": "Q?", "answer_text": "A.", "collection_id": "not-a-uuid"}
    created = await client.post(BASE, json=body, headers=member_h)
    assert (created.status_code, created.json()["detail"]) == (404, "Collection not found")

    ok = await client.post(BASE, json={**body, "collection_id": None}, headers=member_h)
    assert ok.status_code == 201, ok.text
    answer_id = ok.json()["answer_id"]
    updated = await client.patch(
        f"{BASE}/{answer_id}", json={"collection_id": "not-a-uuid"}, headers=member_h
    )
    assert (updated.status_code, updated.json()["detail"]) == (404, "Collection not found")

    from_message = await client.post(
        f"{BASE}/from-message/{uuid4()}",
        json={"title": "T", "collection_id": "not-a-uuid"},
        headers=member_h,
    )
    assert (from_message.status_code, from_message.json()["detail"]) == (
        404,
        "Collection not found",
    )
    from_feedback = await client.post(
        f"{BASE}/from-feedback/{uuid4()}",
        json={"title": "T", "collection_id": "not-a-uuid"},
        headers=member_h,
    )
    assert (from_feedback.status_code, from_feedback.json()["detail"]) == (
        404,
        "Collection not found",
    )
