"""R18-04 review fixes: CSV formula safety, import access, source edits, snapshot cap."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations import dataset_io
from app.domains.evaluations import question_rules as rules
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import ExpectedSourceModel
from app.interfaces.http import evaluation_question_fields as fields
from tests import test_evaluation_dataset_builder_f147 as base
from tests.test_evaluation_dataset_rules_r18_04 import _q

dataset_builder_client = base.dataset_builder_client
_repo = EvaluationRepository()
BASE = "/api/v1/evaluation-sets"


async def _auth(db_session: AsyncSession) -> Any:
    user, org = await base._seed_org_and_user(db_session, role=base.OrganizationRole.admin)
    return user, org, base._headers(token=base._token(user, org), org_id=str(org.id))


# --- M4: CSV cells that a spreadsheet would run --------------------------------------------


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t", "\r"])
def test_formula_cells_are_escaped_and_restored(prefix: str) -> None:
    cell = f"{prefix}SUM(A1)"
    assert dataset_io.csv_safe(cell) == "'" + cell
    assert dataset_io.csv_unescape(dataset_io.csv_safe(cell)) == cell
    assert dataset_io.csv_safe("plain") == "plain" and dataset_io.csv_safe(3) == 3
    assert dataset_io.csv_unescape("'quoted") == "'quoted"  # not one of ours: untouched


def test_a_csv_export_with_formula_cells_round_trips() -> None:
    question = _q(
        question="=HYPERLINK(1)",
        expected_answer="@home",
        metadata_json={"tags": ["-x", "ok"]},
        required_facts=["+1"],
    )
    text = dataset_io.export_questions([question], "csv")
    assert "'=HYPERLINK(1)" in text and "'@home" in text and "'-x,ok" in text
    row = dataset_io.parse_import_rows(text, "csv")[0][0]
    assert row["question"] == "=HYPERLINK(1)" and row["expected_answer"] == "@home"
    assert row["tags"] == "-x,ok"
    assert dataset_io.parse_rule_fields(row)[0]["required_facts"] == ["+1"]
    # JSON export is not escaped.
    assert json.loads(dataset_io.export_questions([question], "json"))[0]["question"] == (
        "=HYPERLINK(1)"
    )


# --- L2: a source needs a valid document id ------------------------------------------------


def test_a_source_document_id_must_be_a_uuid() -> None:
    with pytest.raises(ValidationError):
        ExpectedSourceModel(document_id="nope", page_number=2)
    doc = uuid4()
    assert ExpectedSourceModel(document_id=f" {doc} ").document_id == str(doc)
    assert ExpectedSourceModel(page_number=1).document_id is None


@pytest.mark.asyncio
async def test_a_bad_source_document_id_is_a_422(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L2")
    await db_session.commit()
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "expected_sources": [{"document_id": "nope", "page_number": 3}]},
    )
    assert response.status_code == 422


# --- L3: a legacy edit rewrites only the first source ---------------------------------------


def test_rewrite_first_source_keeps_the_others_and_the_version_of_the_same_document() -> None:
    doc, other, third = uuid4(), uuid4(), uuid4()
    stored = [
        rules.ExpectedSource(page_number=9),
        rules.ExpectedSource(doc, 2, chunk_id="c", document_version_id="v1"),
        rules.ExpectedSource(other, 5),
    ]
    same, index = rules.rewrite_first_source(stored, doc, 4)
    assert index == 1 and same[1] == rules.ExpectedSource(doc, 4, "c", "v1")
    assert same[0] == stored[0] and same[2] == stored[2]
    moved, _ = rules.rewrite_first_source(stored, third, 4)
    assert moved[1] == rules.ExpectedSource(third, 4)  # chunk and version belong to the old one
    dropped, _ = rules.rewrite_first_source([rules.ExpectedSource(doc)], None, None)
    assert dropped == []


def test_a_page_only_edit_keeps_the_other_sources() -> None:
    doc, other = uuid4(), uuid4()
    question = _q(
        expected_document_id=doc,
        expected_page_number=8,
        expected_sources=[
            {"document_id": str(doc), "page_number": 2, "document_version_id": "v1"},
            {"document_id": str(other), "page_number": 5},
        ],
    )
    rules.sync_reference_fields(question, sources=None, legacy_touched=True)
    stored = rules.parse_sources(question.expected_sources)
    assert [(s.document_id, s.page_number) for s in stored] == [(doc, 8), (other, 5)]
    assert stored[0].document_version_id == "v1"
    question.expected_document_id = None
    question.expected_page_number = None
    rules.sync_reference_fields(question, sources=None, legacy_touched=True)
    assert [s.document_id for s in rules.parse_sources(question.expected_sources)] == [other]
    single = _q(expected_sources=[{"document_id": str(doc)}])
    single.expected_document_id = None
    rules.sync_reference_fields(single, sources=None, legacy_touched=True)
    assert single.expected_sources is None


@pytest.mark.asyncio
async def test_patching_the_legacy_document_keeps_other_sources_and_records_its_version(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    first = await base._seed_document(db_session, organization=org, uploader=user)
    second = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L3")
    await db_session.commit()
    created = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={
            "question": "x",
            "expected_sources": [
                {"document_id": str(first.id), "page_number": 2},
                {"page_number": 7},
            ],
        },
    )
    question_id = created.json()["evaluation_question_id"]
    page = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"expected_page_number": 4},
    )
    assert [s["page_number"] for s in page.json()["expected_sources"]] == [4, 7]
    moved = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"expected_document_id": str(second.id)},
    )
    sources = moved.json()["expected_sources"]
    assert [s["document_id"] for s in sources] == [str(second.id), None]
    assert [s["page_number"] for s in sources] == [4, 7]


# --- L1: import checks documents with the same policy ----------------------------------------


@pytest.mark.asyncio
async def test_import_applies_the_access_policy_and_records_the_version(
    dataset_builder_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user, org, headers = await _auth(db_session)
    allowed = await base._seed_document(db_session, organization=org, uploader=user)
    denied = await base._seed_document(db_session, organization=org, uploader=user)
    allowed.current_version_id = None
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L1")
    await db_session.commit()
    real = fields.ensure_document_ids_access

    async def policy(*, document_ids: list[str], **kwargs: Any) -> list[UUID]:
        if str(denied.id) in document_ids:
            raise HTTPException(status_code=404, detail="Document not found")
        return await real(document_ids=document_ids, **kwargs)

    monkeypatch.setattr(fields, "ensure_document_ids_access", policy)
    data = json.dumps(
        [
            {"question": "ok", "expected_document_id": str(allowed.id)},
            {"question": "denied", "expected_document_id": str(denied.id)},
        ]
    )
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "json", "data": data}
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
    assert response.json()["validation_errors"] == ["Row 2: expected document not found"]
    only_denied = json.dumps([{"question": "d2", "expected_document_id": str(denied.id)}])
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import",
        headers=headers,
        json={"format": "json", "data": only_denied},
    )
    assert response.json()["imported"] == 0


@pytest.mark.asyncio
async def test_import_records_the_current_document_version(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    from app.models.document_version import DocumentVersion

    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    version = DocumentVersion(
        document_id=document.id,
        organization_id=org.id,
        version_number=1,
        change_reason="initial_upload",
        filename="a.pdf",
        status="indexed",
    )
    db_session.add(version)
    await db_session.flush()
    document.current_version_id = version.id
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L1v")
    await db_session.commit()
    data = json.dumps([{"question": "q", "expected_document_id": str(document.id), "page": 2}])
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "json", "data": data}
    )
    assert response.json()["imported"] == 1
    stored = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=evset.id))[0]
    source = rules.effective_sources(stored)[0]
    assert source.document_version_id == str(version.id) and source.page_number == 2


# --- L4: snapshot size and single version loads ----------------------------------------------


@pytest.mark.asyncio
async def test_a_dataset_over_the_snapshot_cap_cannot_be_published(
    dataset_builder_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L4")
    for n in range(3):
        await _repo.create_evaluation_question(
            db_session, evaluation_set_id=evset.id, question=f"q{n}"
        )
    await db_session.commit()
    monkeypatch.setattr(settings, "evaluation_max_snapshot_questions", 2)
    response = await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    assert response.status_code == 409 and "more than 2" in response.json()["detail"]
    monkeypatch.setattr(settings, "evaluation_max_snapshot_questions", 3)
    assert (
        await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    ).status_code == 200
    fields.ensure_publishable(3)


@pytest.mark.asyncio
async def test_one_dataset_version_is_loaded_without_listing_them_all(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, _headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L4b")
    await _repo.create_evaluation_question(db_session, evaluation_set_id=evset.id, question="q")
    for _ in range(2):
        await _repo.publish_evaluation_set(
            db_session, evaluation_set_id=evset.id, organization_id=org.id, published_by_id=None
        )
    await db_session.commit()
    latest = await _repo.get_dataset_version(db_session, evaluation_set_id=evset.id)
    first = await _repo.get_dataset_version(
        db_session, evaluation_set_id=evset.id, version_number=1
    )
    missing = await _repo.get_dataset_version(
        db_session, evaluation_set_id=evset.id, version_number=99
    )
    assert latest is not None and first is not None and missing is None
    assert latest.version_number >= first.version_number


# --- L5: import limits, stable issue keys ----------------------------------------------------


def test_the_import_weight_cap_matches_the_api() -> None:
    assert dataset_io.parse_rule_fields({"weight": "1000"})[0]["weight"] == 1000.0
    _fields, problems = dataset_io.parse_rule_fields({"weight": "1001"})
    assert problems == ["weight must be a positive number up to 1000"]


@pytest.mark.asyncio
async def test_the_empty_dataset_issue_has_a_stable_key(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="L5")
    await db_session.commit()
    response = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    issue = response.json()["issues"][0]
    assert issue["issue_type"] == "empty_dataset" and issue["evaluation_question_id"] == "dataset"
