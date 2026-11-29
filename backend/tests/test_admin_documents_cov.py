# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.repositories.documents import DocumentRepository
from app.interfaces.http import admin_documents as admin_docs
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.outbox import OutboxMessage
from app.models.usage import AuditLog
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/documents"


async def _doc(db: AsyncSession, org_id: object, user: User, **fields: object):
    status = fields.pop("status", DocumentStatus.indexed.value)
    doc = await DocumentRepository().create_document(
        db,
        organization_id=org_id,
        uploaded_by_user_id=user.id,
        filename=f"{uuid4().hex[:6]}.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=status,
    )
    for key, value in fields.items():
        setattr(doc, key, value)
    await db.commit()
    return doc


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        (None, (None, None, None, None)),
        ("draft", ("draft", "current", None, None)),
        ("stale", ("stale", "stale", None, None)),
        ("expired", ("expired", "expired", None, None)),
        ("deprecated", ("deprecated", "archived", None, None)),
        ("archived", ("deprecated", "archived", None, None)),
        ("unreviewed", ("current", "needs_review", None, None)),
        ("bogus", (None, None, None, None)),
    ],
)
def test_quality_to_legacy_values_static_mappings(
    state: str | None, expected: tuple[object, ...]
) -> None:
    assert (
        admin_docs._quality_to_legacy_values(state, actor_user_id=uuid4(), quality_reviewer_id=None)
        == expected
    )


def test_quality_to_legacy_values_actor_attribution() -> None:
    actor, reviewer = uuid4(), uuid4()
    verified = admin_docs._quality_to_legacy_values(
        "verified", actor_user_id=actor, quality_reviewer_id=reviewer
    )
    assert verified[:2] == ("verified", "trusted")
    assert verified[2] is not None and verified[3] == actor
    reviewed = admin_docs._quality_to_legacy_values(
        "reviewed", actor_user_id=actor, quality_reviewer_id=reviewer
    )
    assert reviewed[:2] == ("current", "current") and reviewed[3] == reviewer
    fallback = admin_docs._quality_to_legacy_values(
        "reviewed", actor_user_id=actor, quality_reviewer_id=None
    )
    assert fallback[3] == actor


@pytest.mark.asyncio
async def test_trust_status_quality_state_and_successor_validation(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await _doc(db_session, org.id, user)
    successor = await _doc(db_session, org.id, user)
    url = f"{BASE}/{doc.id}/trust-status"

    r = await cov_client.patch(
        url,
        headers=headers,
        json={
            "trust_status": "current",
            "quality_state": "verified",
            "quality_notes": "checked by legal",
            "quality_owner_id": str(user.id),
            "superseded_by_document_id": str(successor.id),
            "stale_after_days": 120,
            "version_label": "v2",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["trust_status"] == "verified"
    assert body["quality_state"] == "verified"
    assert body["review_status"] == "trusted"
    assert body["quality_reviewer_id"] == str(user.id)
    assert body["review_owner_id"] == str(user.id)
    assert body["superseded_by_document_id"] == str(successor.id)
    assert body["trusted_at"] is not None
    assert body["version_label"] == "v2"

    r = await cov_client.patch(
        url, headers=headers, json={"trust_status": "current", "quality_state": "stale"}
    )
    assert r.json()["trust_status"] == "stale"
    assert r.json()["review_status"] == "stale"
    row = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.action == "document.trust_status.updated")
            )
        )
        .scalars()
        .all()
    )
    assert len(row) == 2


@pytest.mark.asyncio
async def test_trust_status_rejects_bad_references_and_cross_org(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    other_user, other_org, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await _doc(db_session, org.id, user)
    foreign_doc = await _doc(db_session, other_org.id, other_user)
    url = f"{BASE}/{doc.id}/trust-status"

    def body(**extra: object) -> dict[str, object]:
        return {"trust_status": "current", **extra}

    r = await cov_client.patch(url, headers=headers, json=body(superseded_by_document_id="nope"))
    assert r.status_code == 422 and "Invalid superseded_by_document_id" in r.json()["detail"]
    for target in (str(uuid4()), str(foreign_doc.id)):
        r = await cov_client.patch(
            url, headers=headers, json=body(superseded_by_document_id=target)
        )
        assert r.status_code == 422
        assert "does not exist" in r.json()["detail"]
    r = await cov_client.patch(url, headers=headers, json=body(review_owner_id="nope"))
    assert r.status_code == 422
    r = await cov_client.patch(url, headers=headers, json=body(quality_owner_id=str(other_user.id)))
    assert r.status_code == 422
    assert "active organization" in r.json()["detail"]

    assert (
        await cov_client.patch(
            f"{BASE}/{foreign_doc.id}/trust-status", headers=headers, json=body()
        )
    ).status_code == 404
    assert (
        await cov_client.patch(f"{BASE}/bad-id/trust-status", headers=headers, json=body())
    ).status_code == 422
    assert (await cov_client.patch(url, headers=other_headers, json=body())).status_code == 404
    for bad in ({"quality_state": "nope"}, {"review_status": "nope"}, {"trust_status": "nope"}):
        assert (
            await cov_client.patch(url, headers=headers, json={"trust_status": "current", **bad})
        ).status_code == 422


@pytest.mark.asyncio
async def test_bulk_trust_status_reports_per_document_outcomes(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    other_user, other_org, _ = await seed_principal(db_session, OrganizationRole.admin)
    mine = await _doc(db_session, org.id, user)
    foreign = await _doc(db_session, other_org.id, other_user)

    r = await cov_client.post(
        f"{BASE}/bulk/trust-status",
        headers=headers,
        json={
            "document_ids": [str(mine.id), str(foreign.id), "not-a-uuid", str(uuid4())],
            "trust_status": "stale",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["updated"] == 1
    assert body["skipped"] == 3
    statuses = {x["document_id"]: x["status"] for x in body["results"]}
    assert statuses[str(mine.id)] == "updated"
    assert statuses[str(foreign.id)] == "skipped"
    assert statuses["not-a-uuid"] == "error"
    assert any("Invalid document_id format" in e for e in body["errors"])
    await db_session.refresh(foreign)
    assert foreign.trust_status != "stale"
    await db_session.refresh(mine)
    assert mine.trust_status == "stale"


@pytest.mark.asyncio
async def test_language_override_and_ocr_config(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    doc = await _doc(db_session, org.id, user)

    r = await cov_client.patch(
        f"{BASE}/{doc.id}/language", headers=headers, json={"language": "de"}
    )
    assert r.status_code == 200
    assert r.json()["language"] == "de"
    assert r.json()["language_source"] == "admin_override"
    assert (
        await cov_client.patch(
            f"{BASE}/{doc.id}/language", headers=headers, json={"language": "xx"}
        )
    ).status_code == 422
    assert (
        await cov_client.patch(f"{BASE}/{doc.id}/language", headers=other_headers, json={})
    ).status_code == 404
    assert (
        await cov_client.patch(f"{BASE}/zzz/language", headers=headers, json={})
    ).status_code == 422

    r = await cov_client.patch(
        f"{BASE}/{doc.id}/ocr-config", headers=headers, json={"ocr_languages": ["en", "de"]}
    )
    assert r.status_code == 200
    assert r.json()["ocr_languages_override"] == "eng+deu"
    r = await cov_client.patch(
        f"{BASE}/{doc.id}/ocr-config", headers=headers, json={"ocr_languages": []}
    )
    assert r.json()["ocr_languages_override"] is None
    r = await cov_client.patch(f"{BASE}/{doc.id}/ocr-config", headers=headers, json={})
    assert r.json()["ocr_languages_override"] is None
    assert (
        await cov_client.patch(
            f"{BASE}/{doc.id}/ocr-config", headers=headers, json={"ocr_languages": ["zz"]}
        )
    ).status_code == 422
    assert (
        await cov_client.patch(
            f"{BASE}/{doc.id}/ocr-config", headers=other_headers, json={"ocr_languages": ["en"]}
        )
    ).status_code == 404
    assert (
        await cov_client.patch(f"{BASE}/x/ocr-config", headers=headers, json={})
    ).status_code == 422


@pytest.mark.asyncio
async def test_ocr_retry_eligibility_and_dispatch(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish = AsyncMock(return_value=None)
    monkeypatch.setattr(admin_docs.task_outbox, "publish", publish)
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    good = await _doc(db_session, org.id, user, ocr_quality_status="low", ocr_avg_confidence=0.31)
    fine = await _doc(db_session, org.id, user, ocr_quality_status="high")

    r = await cov_client.post(f"{BASE}/{fine.id}/ocr-retry", headers=headers)
    assert r.status_code == 422
    assert "only allowed" in r.json()["detail"]
    publish.assert_not_called()

    r = await cov_client.post(f"{BASE}/{good.id}/ocr-retry", headers=headers)
    assert r.status_code == 202, r.text
    assert r.json() == {
        "document_id": str(good.id),
        "ocr_quality_status": "low",
        "ocr_avg_confidence": 0.31,
        "queue_status": "queued",
    }
    publish.assert_awaited_once()
    staged = (await db_session.execute(select(OutboxMessage))).scalars().all()
    assert any(m.task_name == "documents.reindex" for m in staged)
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert "document.ocr_retry.requested" in actions

    assert (
        await cov_client.post(f"{BASE}/{good.id}/ocr-retry", headers=other_headers)
    ).status_code == 404
    assert (await cov_client.post(f"{BASE}/bad/ocr-retry", headers=headers)).status_code == 422


@pytest.mark.asyncio
async def test_deletion_listing_filters_and_retry_guards(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)
    pending = await _doc(db_session, org.id, user, status=DocumentStatus.delete_requested.value)
    failed = await _doc(db_session, org.id, user, status=DocumentStatus.failed.value)
    healthy = await _doc(db_session, org.id, user)

    r = await cov_client.get(f"{BASE}/deletion", headers=headers)
    assert r.status_code == 200
    ids = {i["document_id"] for i in r.json()["items"]}
    assert ids == {str(pending.id)}
    r = await cov_client.get(f"{BASE}/deletion", headers=headers, params={"include_failed": True})
    assert {i["document_id"] for i in r.json()["items"]} == {str(pending.id), str(failed.id)}
    assert r.json()["total"] == 2

    assert (await cov_client.get(f"{BASE}/deletion", headers=member_headers)).status_code == 403
    assert (await cov_client.get(f"{BASE}/deletion", headers=other_headers)).json()["total"] == 0

    r = await cov_client.post(f"{BASE}/deletion/{healthy.id}/retry", headers=headers)
    assert r.status_code == 409
    assert "not retryable" in r.json()["detail"]
    assert (
        await cov_client.post(f"{BASE}/deletion/{pending.id}/retry", headers=other_headers)
    ).status_code == 404
    assert (
        await cov_client.post(f"{BASE}/deletion/nope/retry", headers=headers)
    ).status_code == 422
