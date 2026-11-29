import json
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat import ChatMessage, ChatSession
from app.models.enums import OrganizationRole
from app.models.message_feedback import MessageFeedback
from tests.cov_http3_support import seed_principal, seed_user

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/evaluation-sets"


async def _make_set(client: AsyncClient, headers: dict[str, str], name: str = "Set A") -> str:
    r = await client.post(BASE, headers=headers, json={"name": name})
    assert r.status_code == 201
    return str(r.json()["evaluation_set_id"])


async def _add_q(
    client: AsyncClient, headers: dict[str, str], set_id: str, text: str, **extra: object
) -> dict:
    r = await client.post(
        f"{BASE}/{set_id}/questions", headers=headers, json={"question": text, **extra}
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_update_delete_set_lifecycle_and_404s(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)

    r = await cov_client.patch(f"{BASE}/{set_id}", headers=headers, json={"name": "Renamed"})
    assert r.status_code == 200
    assert r.json()["name"] == "Renamed"

    missing = str(uuid4())
    r = await cov_client.patch(f"{BASE}/{missing}", headers=headers, json={"name": "x"})
    assert r.status_code == 404
    r = await cov_client.patch(f"{BASE}/not-a-uuid", headers=headers, json={"name": "x"})
    assert r.status_code == 404

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.delete(f"{BASE}/{set_id}", headers=member_headers)
    assert r.status_code == 403

    r = await cov_client.delete(f"{BASE}/{set_id}", headers=headers)
    assert r.status_code == 204
    r = await cov_client.delete(f"{BASE}/{set_id}", headers=headers)
    assert r.status_code == 404
    r = await cov_client.delete(f"{BASE}/{missing}", headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_cross_org_set_is_not_visible(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers_a = await seed_principal(db_session)
    _, _, headers_b = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers_a)
    await _add_q(cov_client, headers_a, set_id, "a question")

    for method, path in (
        ("get", f"{BASE}/{set_id}/questions"),
        ("get", f"{BASE}/{set_id}/validate"),
        ("get", f"{BASE}/{set_id}/versions"),
        ("get", f"{BASE}/{set_id}/language-coverage"),
        ("post", f"{BASE}/{set_id}/duplicate"),
    ):
        r = await getattr(cov_client, method)(path, headers=headers_b)
        assert r.status_code == 404, path
    r = await cov_client.post(f"{BASE}/{set_id}/publish", headers=headers_b)
    assert r.status_code == 404
    r = await cov_client.post(
        f"{BASE}/{set_id}/import",
        headers=headers_b,
        json={"format": "json", "data": json.dumps([{"question": "q"}])},
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_publish_requires_questions_then_versions_listed(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)

    r = await cov_client.post(f"{BASE}/{set_id}/publish", headers=headers)
    assert r.status_code == 409

    await _add_q(cov_client, headers, set_id, "What is the leave policy?")
    r = await cov_client.post(f"{BASE}/{set_id}/publish", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["evaluation_set_id"] == set_id
    assert body["question_count"] == 1

    r = await cov_client.get(f"{BASE}/{set_id}/versions", headers=headers)
    assert r.status_code == 200
    assert r.json()["evaluation_set_id"] == set_id
    assert r.json()["total"] == len(r.json()["items"])

    _, member_headers = await seed_user(db_session, org, OrganizationRole.member)
    r = await cov_client.post(f"{BASE}/{set_id}/publish", headers=member_headers)
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_duplicate_copies_questions(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers, "Original")
    await _add_q(cov_client, headers, set_id, "Q one?")
    await _add_q(cov_client, headers, set_id, "Q two?")

    r = await cov_client.post(f"{BASE}/{set_id}/duplicate", headers=headers)
    assert r.status_code == 201
    body = r.json()
    assert body["name"] == "Original (copy)"
    assert body["question_count"] == 2
    assert body["evaluation_set_id"] != set_id

    r = await cov_client.post(f"{BASE}/{uuid4()}/duplicate", headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_import_json_and_csv_with_duplicates_and_validate(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)
    await _add_q(cov_client, headers, set_id, "Existing question")

    data = json.dumps(
        [
            {"question": "Existing Question"},
            {"question": "Fresh one", "expected_answer": "A", "difficulty": "hard"},
            {"question": ""},
        ]
    )
    r = await cov_client.post(
        f"{BASE}/{set_id}/import", headers=headers, json={"format": "json", "data": data}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["imported"] == 1
    assert body["skipped_duplicates"] == 1
    assert len(body["validation_errors"]) == 1

    csv_data = "question,expected_answer,page\nCSV question,Ans,3\n"
    r = await cov_client.post(
        f"{BASE}/{set_id}/import", headers=headers, json={"format": "csv", "data": csv_data}
    )
    assert r.status_code == 200
    assert r.json()["imported"] == 1

    r = await cov_client.post(
        f"{BASE}/{set_id}/import", headers=headers, json={"format": "json", "data": "{nope"}
    )
    assert r.status_code == 422

    r = await cov_client.get(f"{BASE}/{set_id}/validate", headers=headers)
    assert r.status_code == 200
    v = r.json()
    assert v["evaluation_set_id"] == set_id
    assert v["is_valid"] == (v["issue_count"] == 0)
    assert v["issue_count"] == len(v["issues"])


@pytest.mark.asyncio
async def test_update_and_delete_question(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)
    q = await _add_q(cov_client, headers, set_id, "Original?", tags=["a"])
    qid = q["evaluation_question_id"]
    url = f"{BASE}/{set_id}/questions/{qid}"

    r = await cov_client.patch(
        url,
        headers=headers,
        json={"question": "Changed?", "tags": ["b", "c"], "metadata": {"k": "v"}},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["question"] == "Changed?"
    assert body["tags"] == ["b", "c"]
    assert body["metadata"]["k"] == "v"

    r = await cov_client.patch(url, headers=headers, json={"expected_document_id": ""})
    assert r.status_code == 200

    r = await cov_client.patch(
        f"{BASE}/{set_id}/questions/{uuid4()}", headers=headers, json={"question": "x"}
    )
    assert r.status_code == 404
    r = await cov_client.patch(
        f"{BASE}/{set_id}/questions/{uuid4()}", headers=headers, json={"tags": ["x"]}
    )
    assert r.status_code == 404
    r = await cov_client.patch(
        f"{BASE}/{set_id}/questions/bad-id", headers=headers, json={"question": "x"}
    )
    assert r.status_code == 404

    r = await cov_client.delete(url, headers=headers)
    assert r.status_code == 204
    r = await cov_client.delete(url, headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_language_coverage_and_question_language_filter(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)
    await _add_q(cov_client, headers, set_id, "Frage eins", question_language="de")
    await _add_q(cov_client, headers, set_id, "Question one", question_language="en")
    await _add_q(cov_client, headers, set_id, "No language")

    r = await cov_client.get(f"{BASE}/{set_id}/language-coverage", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_question_count"] == 3
    assert body["unlabelled_count"] == 1
    langs = [i["language"] for i in body["items"]]
    assert langs == sorted(langs)
    assert {"de", "en"} <= set(langs)
    assert all(i["has_insufficient_coverage"] for i in body["items"])
    assert body["coverage_warning_languages"] == sorted(langs)

    r = await cov_client.get(
        f"{BASE}/{set_id}/questions", headers=headers, params={"question_language": "de"}
    )
    assert r.status_code == 200
    assert r.json()["total"] == 1


async def _seed_feedback(
    db: AsyncSession, org_id: object, user_id: object, *, question_text: str | None, content: str
) -> MessageFeedback:
    session = ChatSession(organization_id=org_id, user_id=user_id, title="t")
    db.add(session)
    await db.flush()
    msg = ChatMessage(
        chat_session_id=session.id,
        role="user",
        content=content,
    )
    db.add(msg)
    await db.flush()
    fb = MessageFeedback(
        message_id=msg.id,
        user_id=user_id,
        organization_id=org_id,
        rating="down",
        category="incorrect",
        question_text=question_text,
        answer_text="the answer",
        citations_json={"c": 1},
        retrieval_diagnostics_json={"d": 1},
        model_name="m",
    )
    db.add(fb)
    await db.commit()
    return fb


@pytest.mark.asyncio
async def test_convert_feedback_to_cases(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    user, org, headers = await seed_principal(db_session)
    set_id = await _make_set(cov_client, headers)
    fb1 = await _seed_feedback(db_session, org.id, user.id, question_text="Q from fb", content="c1")
    fb2 = await _seed_feedback(db_session, org.id, user.id, question_text=None, content="From msg")
    fb3 = await _seed_feedback(db_session, org.id, user.id, question_text="q from FB", content="c")

    r = await cov_client.post(
        f"{BASE}/from-feedback",
        headers=headers,
        json={
            "evaluation_set_id": set_id,
            "feedback_ids": [str(fb1.id), str(fb2.id), str(fb3.id), "nope", str(uuid4())],
        },
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["created"] == 2
    assert body["skipped"] == 3
    assert body["evaluation_set_id"] == set_id

    r = await cov_client.get(f"{BASE}/{set_id}/questions", headers=headers)
    texts = {i["question"] for i in r.json()["items"]}
    assert texts == {"Q from fb", "From msg"}

    r = await cov_client.post(
        f"{BASE}/from-feedback",
        headers=headers,
        json={"evaluation_set_id": str(uuid4()), "feedback_ids": [str(fb1.id)]},
    )
    assert r.status_code == 404
