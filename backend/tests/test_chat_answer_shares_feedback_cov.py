"""Extra HTTP coverage for answer shares, feedback and chat stats guards."""

from __future__ import annotations

from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from tests import test_answer_shares_f259 as base

client = base.client
CHAT = "/api/v1/chat"


async def _setup(db):
    org, user, _ = await base._create_org_member(db)
    session, _, assistant = await base._create_session_and_messages(
        db, org_id=org.id, user_id=user.id, question="Q?", answer="Answer text."
    )
    await db.commit()
    headers = base._auth_header(base._make_token(str(user.id), str(org.id)))
    return org, user, session, assistant, headers


@pytest.mark.asyncio
async def test_answer_share_limits_and_validation(client, db_session):
    _, _, _, msg, h = await _setup(db_session)
    url = f"{CHAT}/messages/{msg.id}/shares"

    r = await client.post(url, json={"access_mode": "specific_users"}, headers=h)
    assert r.status_code == 422
    assert "allowed_user_ids" in r.json()["detail"]

    for _ in range(10):
        assert (await client.post(url, json={}, headers=h)).status_code == 201
    over = await client.post(url, json={}, headers=h)
    assert over.status_code == 422
    assert "Maximum of 10 active share links per answer" in over.json()["detail"]

    listed = await client.get(url, headers=h)
    assert listed.status_code == 200
    assert listed.json()["total"] == 10


@pytest.mark.asyncio
async def test_answer_share_invalid_ids(client, db_session):
    _, _, _, msg, h = await _setup(db_session)
    for method, path in [
        ("post", f"{CHAT}/messages/not-a-uuid/shares"),
        ("get", f"{CHAT}/messages/not-a-uuid/shares"),
    ]:
        kwargs = {"headers": h}
        if method == "post":
            kwargs["json"] = {}
        r = await getattr(client, method)(path, **kwargs)
        assert r.status_code == 404 and r.json()["detail"] == "Message not found"
    r = await client.delete(f"{CHAT}/messages/{msg.id}/shares/not-a-uuid", headers=h)
    assert r.status_code == 404 and r.json()["detail"] == "Share not found"
    r = await client.delete(f"{CHAT}/messages/bad/shares/{uuid4()}", headers=h)
    assert r.status_code == 404
    r = await client.get(f"{CHAT}/answer-shared/unknown-token", headers=h)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_feedback_roundtrip_and_invalid_ids(client, db_session):
    _, _, session, msg, h = await _setup(db_session)
    url = f"{CHAT}/messages/{msg.id}/feedback"

    put = await client.put(
        url,
        headers=h,
        json={
            "rating": "down",
            "reason": "hallucination",
            "comment": "made things up",
            "category": "wrong_answer",
            "diagnostics": {
                "question_text": "Q?",
                "model_name": "m1",
                "rag_profile_id": "not-a-uuid",
                "llm_provider": "openai",
                "trust_metadata": {"level": "low"},
                "citations": [{"id": "c1"}],
            },
        },
    )
    assert put.status_code == 200, put.text
    body = put.json()
    assert body["rating"] == "down"
    assert body["reason"] == "hallucination"
    assert body["category"] == "wrong_answer"
    assert body["model_name"] == "m1"
    # a malformed rag_profile_id is dropped rather than failing the request
    assert body["rag_profile_id"] is None

    # upsert keeps one feedback row per user and message
    again = await client.put(url, headers=h, json={"rating": "up"})
    assert again.status_code == 200
    assert again.json()["feedback_id"] == body["feedback_id"]
    assert again.json()["rating"] == "up"

    listed = await client.get(f"{CHAT}/sessions/{session.id}/feedback", headers=h)
    assert listed.status_code == 200
    assert [i["rating"] for i in listed.json()["items"]] == ["up"]

    assert (await client.delete(url, headers=h)).status_code == 204
    missing = await client.delete(url, headers=h)
    assert missing.status_code == 404

    bad_put = await client.put(f"{CHAT}/messages/zzz/feedback", headers=h, json={"rating": "up"})
    assert bad_put.status_code == 404 and bad_put.json()["detail"] == "Message not found"
    assert (await client.delete(f"{CHAT}/messages/zzz/feedback", headers=h)).status_code == 404
    bad_list = await client.get(f"{CHAT}/sessions/zzz/feedback", headers=h)
    assert bad_list.status_code == 404
    assert bad_list.json()["detail"] == "Chat session not found"
    invalid = await client.put(url, headers=h, json={"rating": "meh"})
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_feedback_cannot_target_other_organizations_messages(client, db_session):
    _, _, _, msg, _ = await _setup(db_session)
    other_org, other_user, _ = await base._create_org_member(db_session)
    await db_session.commit()
    oh = base._auth_header(base._make_token(str(other_user.id), str(other_org.id)))
    r = await client.put(f"{CHAT}/messages/{msg.id}/feedback", headers=oh, json={"rating": "up"})
    assert r.status_code == 404
    r = await client.post(f"{CHAT}/messages/{msg.id}/shares", headers=oh, json={})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_chat_stats_and_session_update_guards(client, db_session):
    _, _, session, _, h = await _setup(db_session)

    stats = await client.get(f"{CHAT}/stats", headers=h)
    assert stats.status_code == 200, stats.text
    assert stats.json() == {"questions_asked": 1, "total_sessions": 1}

    renamed = await client.patch(f"{CHAT}/sessions/{session.id}", headers=h, json={"title": "New"})
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "New"
    bad = await client.patch(f"{CHAT}/sessions/not-a-uuid", headers=h, json={"title": "x"})
    assert bad.status_code == 404 and bad.json()["detail"] == "Chat session not found"


@pytest.mark.asyncio
async def test_shares_and_feedback_are_limited_to_own_chats(client, db_session):
    org, _, _, msg, own = await _setup(db_session)
    _, colleague, member = await base._create_org_member(db_session)
    member.organization_id = org.id
    await db_session.commit()
    other = base._auth_header(base._make_token(str(colleague.id), str(org.id)))
    shares, feedback = (f"{CHAT}/messages/{msg.id}/{part}" for part in ("shares", "feedback"))
    for headers, codes in ((other, (404, 404, 404)), (own, (201, 200, 200))):
        created = await client.post(shares, json={}, headers=headers)
        listed = await client.get(shares, headers=headers)
        rated = await client.put(feedback, json={"rating": "up"}, headers=headers)
        assert (created.status_code, listed.status_code, rated.status_code) == codes
