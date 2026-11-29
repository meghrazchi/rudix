# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.usage import AuditLog
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

URL = "/api/v1/admin/troubleshooting-bundle/export"


async def _document(db: AsyncSession, org_id: object, user: User, *, failed: bool = False):
    doc = await DocumentRepository().create_document(
        db,
        organization_id=org_id,
        uploaded_by_user_id=user.id,
        filename="secret-report.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.failed.value if failed else DocumentStatus.indexed.value,
    )
    if failed:
        doc.ocr_quality_status = "low"
    await db.commit()
    return doc


@pytest.mark.asyncio
async def test_document_bundle_json_redacts_filename_and_audits(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await _document(db_session, org.id, user, failed=True)

    r = await cov_client.post(
        URL, headers=headers, json={"source_type": "document", "source_id": str(doc.id)}
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    disposition = r.headers["content-disposition"]
    assert disposition.startswith('attachment; filename="bundle_document_')
    assert disposition.endswith('.json"')
    body = r.json()
    assert body["source_id"] == str(doc.id)
    assert body["organization_id"] == str(org.id)
    assert body["exported_by_user_id"] == str(user.id)
    assert body["detail"]["filename"] is None
    assert body["detail"]["status"] == "failed"
    assert {w["code"] for w in body["warnings"]} == {"LOW_OCR_QUALITY", "DOCUMENT_FAILED"}
    assert "secret-report" not in r.text

    row = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "troubleshooting_bundle.export")
        )
    ).scalar_one()
    assert row.metadata_json["source_type"] == "document"
    assert row.metadata_json["bundle_id"] == body["bundle_id"]


@pytest.mark.asyncio
async def test_document_bundle_markdown_and_opt_out_of_redaction(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.owner)
    doc = await _document(db_session, org.id, user)

    r = await cov_client.post(
        URL,
        headers=headers,
        json={
            "source_type": "document",
            "source_id": str(doc.id),
            "include_markdown": True,
            "redaction": {"redact_source_content": False},
        },
    )
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/markdown")
    assert r.headers["content-disposition"].endswith('.md"')
    assert r.text.strip()

    r = await cov_client.post(
        URL,
        headers=headers,
        json={
            "source_type": "document",
            "source_id": str(doc.id),
            "redaction": {"redact_source_content": False},
        },
    )
    assert r.json()["detail"]["filename"] == "secret-report.pdf"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "source_type",
    ["chat_message", "document", "connector_sync", "evaluation_run", "failed_job"],
)
async def test_unknown_source_returns_404(
    cov_client: AsyncClient, db_session: AsyncSession, source_type: str
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    r = await cov_client.post(
        URL, headers=headers, json={"source_type": source_type, "source_id": str(uuid4())}
    )
    assert r.status_code == 404
    assert "not found" in r.json()["detail"]


@pytest.mark.asyncio
async def test_cross_org_document_and_role_gate(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    doc = await _document(db_session, org.id, user)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)

    r = await cov_client.post(
        URL, headers=other_headers, json={"source_type": "document", "source_id": str(doc.id)}
    )
    assert r.status_code == 404

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.post(
        URL, headers=member_headers, json={"source_type": "document", "source_id": str(doc.id)}
    )
    assert r.status_code == 403
    r = await cov_client.post(URL, json={"source_type": "document", "source_id": str(doc.id)})
    assert r.status_code == 401
    r = await cov_client.post(URL, headers=other_headers, json={"source_type": "bogus"})
    assert r.status_code == 422
