# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import admin_documents as admin_docs
from app.models.enums import DocumentStatus, OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/documents"


def test_trust_request_validators_accept_none_and_reject_blank_bulk_ids() -> None:
    req = admin_docs.AdminTrustStatusRequest(
        trust_status="current", review_status=None, quality_state=None
    )
    assert req.review_status is None
    assert req.quality_state is None
    with pytest.raises(ValidationError) as err:
        admin_docs.AdminTrustStatusRequest(trust_status="current", review_status="bogus")
    assert "Invalid review_status" in str(err.value)
    with pytest.raises(ValidationError) as blank:
        admin_docs.BulkAdminTrustStatusRequest(document_ids=["  ", ""], trust_status="current")
    assert "document_ids must not be empty" in str(blank.value)
    ok = admin_docs.BulkAdminTrustStatusRequest(document_ids=[" a ", "b"], trust_status="current")
    assert ok.document_ids == ["a", "b"]


def test_principal_helpers_reject_missing_or_malformed_context() -> None:
    org, user = uuid4(), uuid4()
    good = SimpleNamespace(organization_id=str(org), user_id=str(user))
    assert admin_docs._organization_id_from_principal(good) == org  # type: ignore[arg-type]
    assert admin_docs._principal_user_and_org(good) == (user, org)  # type: ignore[arg-type]
    cases = (
        (SimpleNamespace(organization_id=None, user_id=str(user)), "No active organization"),
        (SimpleNamespace(organization_id="x", user_id=str(user)), "identity context is invalid"),
        (SimpleNamespace(organization_id=str(org), user_id="x"), "identity context is invalid"),
    )
    for principal, text in cases:
        with pytest.raises(HTTPException) as exc:
            admin_docs._principal_user_and_org(principal)  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert text in exc.value.detail
    for principal, text in cases[:2]:
        with pytest.raises(HTTPException) as exc:
            admin_docs._organization_id_from_principal(principal)  # type: ignore[arg-type]
        assert exc.value.status_code == 403
        assert text in exc.value.detail


@pytest.mark.asyncio
async def test_updates_return_404_when_document_vanishes_before_write(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await DocumentRepository().create_document(
        db_session,
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename="a.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.indexed.value,
    )
    await db_session.commit()

    async def _gone(*_args: object, **_kwargs: object) -> None:
        return None

    repo = admin_docs.document_repository
    monkeypatch.setattr(repo, "update_document_trust_status", _gone)
    monkeypatch.setattr(repo, "update_document_language", _gone)
    monkeypatch.setattr(repo, "update_document_ocr_config", _gone)

    for path, body in (
        ("trust-status", {"trust_status": "current"}),
        ("language", {"language": "de"}),
        ("ocr-config", {"ocr_languages": ["en"]}),
    ):
        resp = await cov_client.patch(f"{BASE}/{doc.id}/{path}", headers=headers, json=body)
        assert resp.status_code == 404, path
        assert resp.json()["detail"] == "Document not found"
