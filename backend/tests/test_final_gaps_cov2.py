# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from datetime import date
from enum import Enum
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.quality_gates.schemas.quality_gates import (
    TriggerQualityGateRunRequest,
    UpdateQualityGateRequest,
)
from app.domains.realtime import events as realtime_events
from app.domains.roles.schemas.roles import UpdateCustomRoleRequest
from app.domains.verified_answers.schemas.verified_answers import UpdateVerifiedAnswerRequest
from app.interfaces.http import provider_observability
from app.models.collection import Collection
from app.models.enums import DocumentStatus, OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/source-health/sources"


@pytest.mark.asyncio
async def test_source_error_detail_for_collections_and_failed_files(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    collection = Collection(organization_id=org.id, owner_id=user.id, name="Policies")
    db_session.add(collection)
    document = await DocumentRepository().create_document(
        db_session,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="broken.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.failed.value,
    )
    document.error_message = "extraction failed"
    document.extraction_snapshot = {"warnings": ["low text density", 7]}
    await db_session.commit()

    coll = await cov_client.get(f"{BASE}/collection/{collection.id}/error", headers=headers)
    assert coll.status_code == 200, coll.text
    assert (coll.json()["source_name"], coll.json()["status"]) == ("Policies", "active")

    doc = await cov_client.get(f"{BASE}/file/{document.id}/error", headers=headers)
    assert doc.status_code == 200, doc.text
    body = doc.json()
    assert body["source_type"] == "file"
    assert body["error_message"] == "extraction failed"
    assert body["extraction_warnings"] == ["low text density", "7"]

    foreign = await cov_client.get(f"{BASE}/file/{document.id}/error", headers=other_headers)
    assert foreign.status_code == 404


def test_provider_observability_rejects_oversized_date_ranges() -> None:
    with pytest.raises(HTTPException) as exc:
        provider_observability._resolve_date_range(date(2020, 1, 1), date(2025, 1, 1))
    assert exc.value.status_code == 400
    assert "exceeds maximum" in exc.value.detail


def test_explicit_none_skips_optional_schema_validators() -> None:
    role = UpdateCustomRoleRequest(name=None, base_role=None, permissions=None)
    assert (role.name, role.base_role, role.permissions) == (None, None, None)
    gate = UpdateQualityGateRequest(name=None)
    assert gate.name is None
    run = TriggerQualityGateRunRequest(evaluation_run_id=None, safety_eval_run_id=None)
    assert (run.evaluation_run_id, run.safety_eval_run_id) == (None, None)
    answer = UpdateVerifiedAnswerRequest(title=None, question=None, answer_text=None)
    assert (answer.title, answer.question, answer.answer_text) == (None, None, None)


def test_realtime_scalar_unwraps_non_string_objects_with_a_string_value() -> None:
    class Wrapped:
        def __init__(self, value: object) -> None:
            self.value = value

    assert realtime_events._scalar(Wrapped("running")) == "running"
    assert realtime_events._scalar(Wrapped("x" * 200)) is None
    assert realtime_events._scalar(Wrapped(3)) is None

    class Kind(Enum):
        queued = "queued"

    assert realtime_events._scalar(Kind.queued) == "queued"
