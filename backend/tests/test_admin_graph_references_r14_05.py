# ruff: noqa: I001
"""Reference candidate review endpoints (R14-05)."""

from tests.cov_http3_support import seed_org, seed_user

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.document import Document
from app.models.document_reference import DocumentReference
from app.models.enums import OrganizationRole
from app.models.outbox import OutboxMessage
from app.models.organization import Organization
from app.models.user import User

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/admin/graph/reference-candidates"


@pytest.fixture(autouse=True)
def graph_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)


async def _doc(session: AsyncSession, org: Organization, user: User, name: str) -> Document:
    document = Document(
        organization_id=org.id,
        uploaded_by_user_id=user.id,
        filename=name,
        file_type="txt",
        storage_bucket="documents",
        storage_object_key=f"uploads/{uuid4()}.txt",
        status="indexed",
    )
    session.add(document)
    await session.flush()
    return document


async def _ref(
    session: AsyncSession, source: Document, target: Document, mention: str, status: str
) -> DocumentReference:
    row = DocumentReference(
        organization_id=source.organization_id,
        source_document_id=source.id,
        target_document_id=target.id,
        match_kind="normalized_title",
        mention_hash=mention * 64 if len(mention) == 1 else mention,
        anchor="Policy A",
        page_number=3,
        confidence=0.4,
        candidate_count=2,
        status=status,
    )
    session.add(row)
    await session.flush()
    return row


async def _world(
    session: AsyncSession,
) -> tuple[Organization, User, dict[str, str], list[Document]]:
    org = await seed_org(session)
    user, headers = await seed_user(session, org, OrganizationRole.admin)
    docs = [await _doc(session, org, user, n) for n in ("s.txt", "a.pdf", "b.pdf")]
    return org, user, headers, docs


async def test_list_defaults_to_pending_with_file_names(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers, (source, a, b) = await _world(db_session)
    await _ref(db_session, source, a, "m", "pending")
    await _ref(db_session, source, b, "m", "pending")
    await _ref(db_session, source, b, "n", "resolved")
    resp = await cov_client.get(BASE, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert (body["total"], body["limit"], body["offset"]) == (2, 50, 0)
    item = body["items"][0]
    assert item["source_filename"] == "s.txt"
    assert item["target_filename"] in {"a.pdf", "b.pdf"}
    assert (item["anchor"], item["status"], item["candidate_count"]) == ("Policy A", "pending", 2)
    assert "text" not in item
    resolved = await cov_client.get(BASE, headers=headers, params={"status": "resolved"})
    assert resolved.json()["total"] == 1
    page = await cov_client.get(BASE, headers=headers, params={"limit": 1, "offset": 1})
    assert len(page.json()["items"]) == 1


async def test_list_validates_query_and_hides_other_organizations(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers, (source, a, _) = await _world(db_session)
    await _ref(db_session, source, a, "m", "pending")
    other_org = await seed_org(db_session, "Other")
    _, other_headers = await seed_user(db_session, other_org, OrganizationRole.admin)
    assert (await cov_client.get(BASE, headers=other_headers)).json()["total"] == 0
    for params in ({"status": "bogus"}, {"limit": 0}, {"limit": 101}, {"offset": -1}):
        assert (await cov_client.get(BASE, headers=headers, params=params)).status_code == 422


async def test_roles_authentication_and_graph_switch(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, headers, (source, a, _) = await _world(db_session)
    row = await _ref(db_session, source, a, "m", "pending")
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    assert (await cov_client.get(BASE, headers=member)).status_code == 403
    body = {"decision": "approve"}
    assert (
        await cov_client.post(f"{BASE}/{row.id}/decision", headers=member, json=body)
    ).status_code == 403
    assert (await cov_client.get(BASE)).status_code in {401, 403}
    monkeypatch.setattr(settings, "enterprise_graph_enabled", False)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    off = await cov_client.get(BASE, headers=headers)
    assert (off.status_code, off.json()["detail"]) == (503, "enterprise_graph_disabled")
    refreshed = await db_session.get(DocumentReference, row.id)
    assert refreshed is not None and refreshed.status == "pending"


async def test_approve_closes_siblings_queues_a_sync_and_audits(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, user, headers, (source, a, b) = await _world(db_session)
    user_id, source_id = user.id, source.id
    first = await _ref(db_session, source, a, "m", "pending")
    second = await _ref(db_session, source, b, "m", "pending")
    resp = await cov_client.post(
        f"{BASE}/{first.id}/decision", headers=headers, json={"decision": "approve"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["closed_siblings"] == 1
    assert body["candidate"]["status"] == "approved"
    assert body["candidate"]["confidence"] == 0.9
    db_session.expire_all()
    rows = {r.id: r for r in (await db_session.execute(select(DocumentReference))).scalars()}
    assert rows[first.id].status == "approved" and rows[first.id].reviewer_id == user_id
    assert rows[second.id].status == "rejected"
    outbox = (await db_session.execute(select(OutboxMessage))).scalars().all()
    assert [m.kwargs["document_id"] for m in outbox] == [str(source_id)]


async def test_reject_and_repeat_decisions(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers, (source, a, _) = await _world(db_session)
    row = await _ref(db_session, source, a, "m", "pending")
    url = f"{BASE}/{row.id}/decision"
    done = await cov_client.post(url, headers=headers, json={"decision": "reject"})
    assert done.json()["candidate"]["status"] == "rejected"
    again = await cov_client.post(url, headers=headers, json={"decision": "approve"})
    assert (again.status_code, again.json()["detail"]) == (409, "reference_already_decided")
    bad = await cov_client.post(url, headers=headers, json={"decision": "maybe"})
    assert bad.status_code == 422


async def test_decision_on_another_organizations_candidate_is_not_found(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, _, (source, a, _) = await _world(db_session)
    row = await _ref(db_session, source, a, "m", "pending")
    other_org = await seed_org(db_session, "Other")
    _, other_headers = await seed_user(db_session, other_org, OrganizationRole.admin)
    resp = await cov_client.post(
        f"{BASE}/{row.id}/decision", headers=other_headers, json={"decision": "approve"}
    )
    assert (resp.status_code, resp.json()["detail"]) == (404, "reference_not_found")
    missing = await cov_client.post(
        f"{BASE}/{uuid4()}/decision", headers=other_headers, json={"decision": "approve"}
    )
    assert missing.status_code == 404
    assert UUID(str(row.id)) == row.id
    refreshed = await db_session.get(DocumentReference, row.id)
    assert refreshed is not None and refreshed.status == "pending"
