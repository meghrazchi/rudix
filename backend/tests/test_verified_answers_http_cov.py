"""HTTP route coverage for /verified-answers (workflow, F328 actions, search)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio

from app.models.chat import ChatMessage, ChatSession
from app.models.citation import Citation
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.feedback_review_item import FeedbackReviewItem
from app.models.message_feedback import MessageFeedback
from tests.cov_http_helpers import auth_headers, make_user

pytest_plugins = ["tests.cov_http_helpers"]

BASE = "/api/v1/verified-answers"


@pytest_asyncio.fixture
async def reviewer_h(db, org):
    user = await make_user(db, org, OrganizationRole.reviewer.value)
    return auth_headers(user, org, OrganizationRole.reviewer.value)


@pytest_asyncio.fixture
async def viewer_h(db, org):
    user = await make_user(db, org, OrganizationRole.viewer.value)
    return auth_headers(user, org, OrganizationRole.viewer.value)


def _cit(doc_id) -> dict:
    return {"document_id": str(doc_id), "text_snippet": "evidence", "page_number": 2}


async def _doc(db, org) -> Document:
    doc = Document(
        organization_id=org.id,
        filename="a.pdf",
        original_filename="a.pdf",
        file_size=10,
        mime_type="application/pdf",
        status="indexed",
        storage_path="p/a.pdf",
    )
    db.add(doc)
    await db.flush()
    return doc


async def _new(client, h, **over):
    body = {"title": " T ", "question": "Q?", "answer_text": "A.", "requires_citations": False}
    body.update(over)
    r = await client.post(BASE, json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_create_get_list_filters(client, member_h, viewer_h, other_h, db, org):
    doc = await _doc(db, org)
    card = await _new(
        client, member_h, tags="a,b", requires_citations=True, citations=[_cit(doc.id)]
    )
    assert card["title"] == "T"
    assert card["status"] == "draft"
    assert card["citations"][0]["page_number"] == 2
    aid = card["answer_id"]

    got = await client.get(f"{BASE}/{aid}", headers=viewer_h)
    assert got.status_code == 200 and got.json()["answer_id"] == aid

    lst = await client.get(
        BASE, headers=viewer_h, params={"status": "draft", "query": "Q", "limit": 10}
    )
    assert lst.status_code == 200
    assert lst.json()["total"] == 1
    assert lst.json()["items"][0]["answer_id"] == aid

    bad = await client.get(BASE, headers=viewer_h, params={"collection_id": "x"})
    assert bad.status_code in (400, 404, 422)
    ok = await client.get(
        BASE,
        headers=viewer_h,
        params={"collection_id": str(uuid4()), "owner_id": str(uuid4())},
    )
    assert ok.status_code == 200 and ok.json()["total"] == 0

    # organization isolation
    assert (await client.get(f"{BASE}/{aid}", headers=other_h)).status_code == 404
    assert (await client.get(BASE, headers=other_h)).json()["total"] == 0
    r = await client.get(f"{BASE}/{uuid4()}", headers=viewer_h)
    assert r.status_code == 404 and r.json()["detail"] == "Verified answer not found"


@pytest.mark.asyncio
async def test_viewer_cannot_write(client, viewer_h):
    r = await client.post(
        BASE, json={"title": "t", "question": "q", "answer_text": "a"}, headers=viewer_h
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_update_edit_reverts_and_archived_blocked(client, member_h, admin_h, db, org):
    doc = await _doc(db, org)
    card = await _new(client, member_h)
    aid = card["answer_id"]

    upd = await client.patch(
        f"{BASE}/{aid}",
        json={
            "title": "New",
            "citations": [_cit(doc.id)],
            "requires_citations": True,
            "change_reason": "fix",
        },
        headers=member_h,
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["title"] == "New"
    assert len(upd.json()["citations"]) == 1

    versions = await client.get(f"{BASE}/{aid}/versions", headers=member_h)
    assert versions.status_code == 200
    assert versions.json()["total"] == len(versions.json()["items"]) >= 1

    r = await client.patch(f"{BASE}/{uuid4()}", json={"title": "x"}, headers=member_h)
    assert r.status_code == 404
    r = await client.get(f"{BASE}/{uuid4()}/versions", headers=member_h)
    assert r.status_code == 404

    # Full workflow: submit -> approve -> edit reverts to draft
    assert (
        await client.post(f"{BASE}/{aid}/submit-for-review", headers=member_h)
    ).status_code == 200
    r = await client.post(f"{BASE}/{aid}/submit-for-review", headers=member_h)
    assert r.status_code == 409
    r = await client.post(f"{BASE}/{aid}/approve", json={"note": "ok"}, headers=admin_h)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    r = await client.patch(f"{BASE}/{aid}", json={"question": "Q2"}, headers=member_h)
    assert r.json()["status"] == "draft"

    # archive
    assert (await client.delete(f"{BASE}/{aid}", headers=member_h)).status_code == 403
    assert (await client.delete(f"{BASE}/{aid}", headers=admin_h)).status_code == 204
    r = await client.patch(f"{BASE}/{aid}", json={"title": "x"}, headers=member_h)
    assert r.status_code == 409
    assert (await client.delete(f"{BASE}/{uuid4()}", headers=admin_h)).status_code == 404


@pytest.mark.asyncio
async def test_review_publish_flow_and_guards(client, member_h, reviewer_h, admin_h, db, org):
    doc = await _doc(db, org)
    card = await _new(client, member_h, requires_citations=True)
    aid = card["answer_id"]

    # citations required but missing
    r = await client.post(f"{BASE}/{aid}/submit-for-review", headers=member_h)
    assert r.status_code == 422
    assert "citation" in r.json()["detail"]

    await client.patch(f"{BASE}/{aid}", json={"citations": [_cit(doc.id)]}, headers=member_h)
    await client.post(f"{BASE}/{aid}/submit-for-review", headers=member_h)

    # members cannot approve/reject/publish
    assert (
        await client.post(f"{BASE}/{aid}/approve", json={}, headers=member_h)
    ).status_code == 403
    assert (await client.post(f"{BASE}/{aid}/publish", headers=member_h)).status_code == 403

    # reviewer rejects, status goes to rejected and cannot be rejected again
    rej = await client.post(f"{BASE}/{aid}/reject", json={"note": "weak"}, headers=reviewer_h)
    assert rej.status_code == 200, rej.text
    assert rej.json()["rejection_note"] == "weak"
    again = await client.post(f"{BASE}/{aid}/reject", json={"note": "weak"}, headers=reviewer_h)
    assert again.status_code == 409
    r = await client.post(f"{BASE}/{aid}/approve", json={}, headers=reviewer_h)
    assert r.status_code == 409

    # unapproved cannot be published
    r = await client.post(f"{BASE}/{aid}/publish", headers=admin_h)
    assert r.status_code == 409

    # resubmit (rejected -> draft first via edit)
    card2 = await _new(client, member_h, requires_citations=True, citations=[_cit(doc.id)])
    a2 = card2["answer_id"]
    await client.post(f"{BASE}/{a2}/submit-for-review", headers=member_h)
    ap = await client.post(f"{BASE}/{a2}/approve", json={}, headers=reviewer_h)
    assert ap.json()["status"] == "approved"
    pub = await client.post(f"{BASE}/{a2}/publish", headers=admin_h)
    assert pub.status_code == 200 and pub.json()["status"] == "published"
    assert pub.json()["published_at"] is not None

    # deprecate / restore / duplicate
    assert (await client.post(f"{BASE}/{a2}/deprecate", headers=member_h)).status_code == 403
    dep = await client.post(f"{BASE}/{a2}/deprecate", headers=admin_h)
    assert dep.status_code == 200 and dep.json()["status"] == "deprecated"
    assert (await client.post(f"{BASE}/{a2}/deprecate", headers=admin_h)).status_code == 409
    res = await client.post(f"{BASE}/{a2}/restore", headers=admin_h)
    assert res.status_code == 200 and res.json()["status"] == "draft"
    assert (await client.post(f"{BASE}/{a2}/restore", headers=admin_h)).status_code == 409
    dup = await client.post(f"{BASE}/{a2}/duplicate", headers=member_h)
    assert dup.status_code == 201
    assert dup.json()["answer_id"] != a2
    assert dup.json()["status"] == "draft"
    assert (await client.post(f"{BASE}/{uuid4()}/duplicate", headers=member_h)).status_code == 404
    assert (await client.post(f"{BASE}/{uuid4()}/deprecate", headers=admin_h)).status_code == 404
    assert (await client.post(f"{BASE}/{uuid4()}/restore", headers=admin_h)).status_code == 404
    assert (await client.post(f"{BASE}/{uuid4()}/publish", headers=admin_h)).status_code == 404
    r = await client.post(f"{BASE}/{uuid4()}/approve", json={}, headers=admin_h)
    assert r.status_code == 404
    r = await client.post(f"{BASE}/{uuid4()}/reject", json={"note": "n"}, headers=admin_h)
    assert r.status_code == 404
    r = await client.post(f"{BASE}/{uuid4()}/submit-for-review", headers=admin_h)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_is_stale_flags(client, member_h):
    yesterday = (datetime.now(UTC) - timedelta(days=2)).date().isoformat()
    card = await _new(client, member_h, expiry_date=yesterday)
    assert card["is_stale"] is True
    fresh = await _new(client, member_h)
    assert fresh["is_stale"] is False


@pytest.mark.asyncio
async def test_search_match_published_only(client, member_h, admin_h):
    card = await _new(client, member_h, title="Refund policy", question="refund policy?")
    aid = card["answer_id"]
    r = await client.get(f"{BASE}/search/match", params={"query": "refund"}, headers=member_h)
    assert r.status_code == 200 and r.json()["total"] == 0
    await client.post(f"{BASE}/{aid}/submit-for-review", headers=member_h)
    await client.post(f"{BASE}/{aid}/approve", json={}, headers=admin_h)
    await client.post(f"{BASE}/{aid}/publish", headers=admin_h)
    r = await client.get(
        f"{BASE}/search/match",
        params={"query": "refund policy", "limit": 3, "collection_id": str(uuid4())},
        headers=member_h,
    )
    assert r.status_code == 200
    r2 = await client.get(f"{BASE}/search/match", params={"query": "refund"}, headers=member_h)
    assert [i["answer_id"] for i in r2.json()["items"]] == [aid]
    assert (await client.get(f"{BASE}/search/match", headers=member_h)).status_code == 422


async def _message(db, org, user, *, with_citation: bool):
    session = ChatSession(organization_id=org.id, user_id=user.id, title="s")
    db.add(session)
    await db.flush()
    msg = ChatMessage(chat_session_id=session.id, role="assistant", content="The answer is 42.")
    db.add(msg)
    await db.flush()
    if with_citation:
        doc = await _doc(db, org)
        db.add(
            Citation(
                chat_message_id=msg.id,
                document_id=doc.id,
                chunk_id=uuid4(),
                text_snippet="snip",
                page_number=1,
                similarity_score=0.9,
            )
        )
        await db.flush()
    return msg


@pytest.mark.asyncio
async def test_create_from_message(client, member_h, member_user, other_h, db, org):
    plain = await _message(db, org, member_user, with_citation=False)
    r = await client.post(
        f"{BASE}/from-message/{plain.id}", json={"title": "From chat"}, headers=member_h
    )
    assert r.status_code == 201, r.text
    assert r.json()["answer_text"] == "The answer is 42."
    assert r.json()["question"] == "The answer is 42."
    assert r.json()["source_message_id"] == str(plain.id)
    assert r.json()["requires_citations"] is False

    cited = await _message(db, org, member_user, with_citation=True)
    r = await client.post(
        f"{BASE}/from-message/{cited.id}",
        json={"title": "Cited", "question": "What?"},
        headers=member_h,
    )
    assert r.status_code == 201, r.text
    assert r.json()["requires_citations"] is True
    assert len(r.json()["citations"]) == 1
    assert r.json()["question"] == "What?"

    r = await client.post(f"{BASE}/from-message/{uuid4()}", json={"title": "x"}, headers=member_h)
    assert r.status_code == 404 and r.json()["detail"] == "Chat message not found"


@pytest.mark.asyncio
async def test_create_from_feedback_item(client, member_h, member_user, other_h, db, org):
    msg = await _message(db, org, member_user, with_citation=False)
    fb = MessageFeedback(
        message_id=msg.id, user_id=member_user.id, organization_id=org.id, rating="down"
    )
    db.add(fb)
    await db.flush()
    item = FeedbackReviewItem(feedback_id=fb.id, organization_id=org.id)
    db.add(item)
    await db.flush()

    r = await client.post(f"{BASE}/from-feedback/{item.id}", json={"title": "FB"}, headers=member_h)
    assert r.status_code == 201, r.text
    assert r.json()["answer_text"] == "The answer is 42."
    assert r.json()["requires_citations"] is False

    # other organisation cannot promote this item
    r = await client.post(f"{BASE}/from-feedback/{item.id}", json={"title": "FB"}, headers=other_h)
    assert r.status_code == 404 and r.json()["detail"] == "Feedback item not found"


@pytest.mark.asyncio
async def test_create_from_message_uses_own_chats_only(
    client, member_h, admin_h, other_h, member_user, db, org
):
    message = await _message(db, org, member_user, with_citation=True)
    url = f"{BASE}/from-message/{message.id}"
    for headers in (other_h, admin_h):
        r = await client.post(url, json={"title": "x"}, headers=headers)
        assert r.status_code == 404 and r.json()["detail"] == "Chat message not found"
    assert (await client.post(url, json={"title": "x"}, headers=member_h)).status_code == 201
