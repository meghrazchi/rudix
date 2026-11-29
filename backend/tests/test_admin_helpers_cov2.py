# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.interfaces.http import admin
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog, UsageEvent

pytest_plugins = ["tests.cov_http3_support"]


def test_bucket_accumulator_averages_are_none_until_values_arrive() -> None:
    bucket = admin._BucketAccumulator(
        period_start=datetime.now(tz=UTC), period_end=datetime.now(tz=UTC)
    )
    assert bucket.average_confidence() is None
    assert bucket.average_latency_ms() is None

    bucket.add_event(
        UsageEvent(
            organization_id=uuid4(),
            event_type="chat.answer",
            input_tokens=10,
            output_tokens=5,
            cost_usd=Decimal("0.5"),
            metadata_json={"confidence_score": 0.5, "latency_ms": -20},
        )
    )
    assert bucket.questions_asked == 1
    assert bucket.average_confidence() == 0.5
    # negative latencies are clamped to zero instead of dragging the average down
    assert bucket.average_latency_ms() == 0.0


def _filters(**overrides: object) -> admin._AuditFilterState:
    args: dict[str, object] = {
        "actor": None,
        "user_id": None,
        "entity": None,
        "resource_type": None,
        "action": None,
        "resource_id": None,
        "request_id": None,
        "session_id": None,
        "ip_address": None,
        "document_id": None,
        "collection_id": None,
        "result": "all",
        "severity": None,
        "search": None,
    }
    args.update(overrides)
    return admin._resolve_audit_filter_state(**args)  # type: ignore[arg-type]


def test_audit_filter_actor_is_resolved_as_system_user_id_or_email() -> None:
    assert _filters().actor_user_id is None
    for system in ("system", " SERVICE "):
        state = _filters(actor=system)
        assert state.system_actor_only is True
        assert state.actor_user_id is None
    user = uuid4()
    by_id = _filters(actor=str(user))
    assert by_id.actor_user_id == user
    assert by_id.actor_email is None
    by_email = _filters(actor=" Ada@Example.COM ")
    assert by_email.actor_email == "ada@example.com"
    assert by_email.actor_user_id is None
    blank = _filters(actor="   ")
    assert (blank.actor_user_id, blank.actor_email, blank.system_actor_only) == (None, None, False)
    # an explicit user_id wins over a free-text actor
    explicit = uuid4()
    assert _filters(actor="system", user_id=explicit).actor_user_id == explicit


def test_audit_filter_entity_and_resource_type_must_agree() -> None:
    with pytest.raises(HTTPException) as exc:
        _filters(entity="document", resource_type="collection")
    assert exc.value.status_code == 400
    assert "must match" in exc.value.detail
    assert _filters(resource_type="document").entity == "document"
    state = _filters(severity=" WARNING ", search="  Hello  ", result="failure")
    assert (state.severity, state.search, state.result) == ("warning", "hello", "failure")


def test_audit_item_prefers_resource_id_for_collections() -> None:
    collection_id = uuid4()
    log = AuditLog(
        id=uuid4(),
        organization_id=uuid4(),
        action="collection.updated",
        resource_type="collection",
        resource_id=collection_id,
        metadata_json={"collection_id": "from-metadata"},
        created_at=datetime.now(tz=UTC),
    )
    item = admin._to_audit_log_item(log)
    assert item.collection_id == str(collection_id)
    assert item.document_id is None


@pytest.mark.asyncio
async def test_usage_export_accepts_feature_area_filter(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    resp = await cov_client.get(
        "/api/v1/admin/usage/export", headers=headers, params={"feature_area": "chat"}
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
