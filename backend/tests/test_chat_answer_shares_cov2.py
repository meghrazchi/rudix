from __future__ import annotations

from uuid import uuid4

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.models.citation import Citation
from tests import test_answer_shares_f259 as base

client = base.client
CHAT = "/api/v1/chat"


async def _share(db, client):
    org, user, _ = await base._create_org_member(db)
    _, _, assistant = await base._create_session_and_messages(
        db, org_id=org.id, user_id=user.id, question="Q?", answer="Answer text."
    )
    await db.commit()
    headers = base._auth_header(base._make_token(str(user.id), str(org.id)))
    created = await client.post(f"{CHAT}/messages/{assistant.id}/shares", json={}, headers=headers)
    assert created.status_code == 201
    return assistant, created.json()["token"], headers


@pytest.mark.asyncio
async def test_shared_answer_is_404_when_answer_message_was_removed(client, db_session):
    assistant, token, headers = await _share(db_session, client)
    await db_session.delete(assistant)
    await db_session.commit()

    resp = await client.get(f"{CHAT}/answer-shared/{token}", headers=headers)
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Share link not found, expired, or revoked."


@pytest.mark.asyncio
async def test_shared_answer_citation_without_known_document_has_no_trust_warning(
    client, db_session
):
    assistant, token, headers = await _share(db_session, client)
    db_session.add(
        Citation(
            chat_message_id=assistant.id,
            document_id=uuid4(),
            chunk_id=uuid4(),
            text_snippet="orphan snippet",
        )
    )
    await db_session.commit()

    resp = await client.get(f"{CHAT}/answer-shared/{token}", headers=headers)
    assert resp.status_code == 200
    (citation,) = resp.json()["citations"]
    assert citation["text_snippet"] == "orphan snippet"
    assert citation["filename"] is None
    assert citation["source_trust_status"] is None
    assert citation["source_freshness_warning"] is False
    assert citation["source_freshness_warning_reason"] is None
