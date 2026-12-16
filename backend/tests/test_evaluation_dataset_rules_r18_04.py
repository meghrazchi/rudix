"""Question rule fields (R18-04): helpers, import and export, builder API, versions, tenancy."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations import dataset_io
from app.domains.evaluations import question_rules as rules
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import ExpectedSourceModel
from app.models.evaluation import EvaluationQuestion
from tests import test_evaluation_dataset_builder_f147 as base

dataset_builder_client = base.dataset_builder_client
_repo = EvaluationRepository()
BASE = "/api/v1/evaluation-sets"


def _q(**kw: Any) -> Any:
    values: dict[str, Any] = {
        "id": uuid4(),
        "question": "What?",
        "expected_answer": None,
        "expected_document_id": None,
        "expected_page_number": None,
        "expected_sources": None,
        "expected_behavior": None,
        "required_facts": None,
        "forbidden_content": None,
        "weight": None,
        "split": None,
        "difficulty": None,
        "metadata_json": {},
        "question_language": None,
        "expected_answer_language": None,
        "source_language": None,
        "translation_notes": None,
    }
    return SimpleNamespace(**{**values, **kw})


# --- pure helpers ---------------------------------------------------------------------------


def test_the_single_reference_reads_as_a_one_element_list() -> None:
    doc = uuid4()
    legacy = _q(expected_document_id=doc, expected_page_number=4)
    assert rules.effective_sources(legacy) == [rules.ExpectedSource(doc, 4)]
    assert rules.source_document_ids(legacy) == [doc]
    assert rules.effective_sources(_q()) == []
    assert rules.effective_sources(_q(expected_page_number=2)) == [rules.ExpectedSource(None, 2)]
    stored = _q(expected_document_id=doc, expected_sources=[{"document_id": str(uuid4())}])
    assert rules.source_document_ids(stored) != [doc]  # stored sources win


def test_source_parsing_ignores_garbage() -> None:
    assert rules.parse_source("x") is None
    assert rules.parse_source({"document_id": "nope"}) is None
    assert rules.parse_source({"page_number": True}) is None
    assert rules.parse_source({"page_number": 0}) is None
    assert rules.parse_source({"chunk_id": "  c1 "}) == rules.ExpectedSource(chunk_id="c1")
    assert rules.parse_sources("x") == []
    many = [{"page_number": n} for n in range(1, 40)]
    assert len(rules.parse_sources(many)) == rules.MAX_SOURCES
    assert rules.parse_source({"document_id": uuid4(), "document_version_id": 5}) is not None


def test_behavior_split_and_weight_fall_back_to_the_legacy_rules() -> None:
    assert rules.effective_behavior(_q()) == "refuse"  # no expected answer means refuse
    assert rules.effective_behavior(_q(expected_answer="  ")) == "refuse"
    assert rules.effective_behavior(_q(expected_answer="yes")) == "answer"
    assert rules.effective_behavior(_q(expected_behavior="clarify")) == "clarify"
    assert rules.effective_behavior(_q(expected_behavior="bogus")) == "refuse"
    assert rules.effective_split(_q()) == "test"
    assert rules.effective_split(_q(split="dev")) == "dev"
    assert rules.effective_split(_q(split="x")) == "test"
    assert rules.effective_weight(_q()) == 1.0
    assert rules.effective_weight(_q(weight=2)) == 2.0
    assert rules.effective_weight(_q(weight=-1)) == 1.0
    assert rules.effective_weight(_q(weight=True)) == 1.0


def test_text_lists_are_trimmed_and_deduplicated() -> None:
    assert rules.clean_text_list(["  a ", "a", "", 3, "b"]) == ["a", "b"]
    assert rules.clean_text_list([]) is None
    assert rules.clean_text_list("a") is None
    assert rules.sources_to_json([]) is None


def test_sync_keeps_sources_and_legacy_fields_in_step() -> None:
    doc, other = uuid4(), uuid4()
    question = EvaluationQuestion(question="q")
    rules.sync_reference_fields(
        question,
        sources=[rules.ExpectedSource(other, 2), rules.ExpectedSource(doc, 5)],
        legacy_touched=False,
    )
    assert (question.expected_document_id, question.expected_page_number) == (other, 2)
    assert len(question.expected_sources or []) == 2
    rules.sync_reference_fields(question, sources=[], legacy_touched=False)
    assert question.expected_sources is None and question.expected_document_id is None
    rules.sync_reference_fields(
        question, sources=[rules.ExpectedSource(page_number=3)], legacy_touched=False
    )
    assert (question.expected_document_id, question.expected_page_number) == (None, 3)
    question.expected_document_id = doc
    rules.sync_reference_fields(question, sources=None, legacy_touched=True)
    assert question.expected_sources is not None
    assert question.expected_sources[0]["document_id"] == str(doc)
    rules.sync_reference_fields(question, sources=None, legacy_touched=False)  # nothing to do
    question.expected_document_id = None
    question.expected_page_number = None
    rules.sync_reference_fields(question, sources=None, legacy_touched=True)
    assert question.expected_sources is None


def test_snapshot_entries_round_trip_and_old_versions_have_none() -> None:
    doc = uuid4()
    question = _q(expected_document_id=doc, expected_page_number=2, expected_behavior="answer")
    entry = rules.question_to_snapshot(question)
    assert entry["expected_sources"][0]["document_id"] == str(doc)
    assert rules.snapshot_questions({"snapshot_format": 2, "questions": [entry, 5]}) == [entry]
    assert rules.snapshot_questions({"question_count": 1}) is None
    assert rules.snapshot_questions({"snapshot_format": 2, "questions": "x"}) is None
    assert rules.snapshot_questions("x") is None


# --- import and export ----------------------------------------------------------------------


def test_rule_fields_parse_from_json_and_csv_cells() -> None:
    doc = uuid4()
    fields, problems = dataset_io.parse_rule_fields(
        {
            "expected_document_id": str(doc),
            "expected_sources": json.dumps([{"document_id": str(doc), "page_number": 2}]),
            "expected_behavior": "Clarify",
            "split": "DEV",
            "weight": "2.5",
            "required_facts": "a | b",
            "forbidden_content": ["x", "x", "y"],
        }
    )
    assert problems == []
    assert fields["expected_behavior"] == "clarify" and fields["split"] == "dev"
    assert fields["weight"] == 2.5 and fields["required_facts"] == ["a", "b"]
    assert fields["forbidden_content"] == ["x", "y"]
    assert dataset_io.referenced_document_ids(fields) == [doc]
    assert dataset_io.collect_import_document_ids([{"expected_document_id": str(doc)}, 5]) == {doc}


@pytest.mark.parametrize(
    ("row", "fragment"),
    [
        ({"expected_sources": "{"}, "expected_sources"),
        ({"expected_sources": '["x"]'}, "list of objects"),
        ({"expected_sources": [{"page_number": 0}]}, "without document"),
        ({"expected_document_id": "nope"}, "not a valid id"),
        ({"expected_behavior": "maybe"}, "answer, refuse or clarify"),
        ({"split": "val"}, "dev or test"),
        ({"weight": "abc"}, "positive number"),
        ({"weight": "0"}, "positive number"),
        ({"required_facts": "[1"}, "list of text"),
        ({"forbidden_content": [1, 2]}, "list of text"),
    ],
)
def test_invalid_rule_fields_are_reported(row: dict[str, Any], fragment: str) -> None:
    _fields, problems = dataset_io.parse_rule_fields(row)
    assert any(fragment in problem for problem in problems)


def test_import_rows_parse_and_limit() -> None:
    assert dataset_io.parse_import_rows("{", "json")[1][0].startswith("JSON parse error")
    assert dataset_io.parse_import_rows('{"a": 1}', "json") == ([], [])
    rows, errors = dataset_io.parse_import_rows("question,x\nq1,\n", "csv")
    assert rows == [{"question": "q1", "x": ""}] and errors == []
    big = "question\n" + "\n".join(f"q{n}" for n in range(1005))
    assert dataset_io.parse_import_rows(big, "csv")[1] == [
        "Import limited to 1000 rows per request"
    ]


def test_export_is_importable_again_in_both_formats() -> None:
    doc = uuid4()
    question = _q(
        question="Q, with comma",
        expected_answer="A",
        expected_document_id=doc,
        expected_page_number=2,
        expected_behavior="answer",
        required_facts=["f1", "f2"],
        forbidden_content=["bad"],
        weight=2.0,
        split="dev",
        metadata_json={"tags": ["t1", "t2"]},
    )
    for fmt in ("json", "csv"):
        text = dataset_io.export_questions([question, _q(question="plain")], fmt)
        rows, errors = dataset_io.parse_import_rows(text, fmt)
        assert errors == [] and len(rows) == 2
        fields, problems = dataset_io.parse_rule_fields(rows[0])
        assert problems == []
        assert fields["required_facts"] == ["f1", "f2"] and fields["split"] == "dev"
        assert fields["weight"] == 2.0 and fields["expected_behavior"] == "answer"
        assert dataset_io.referenced_document_ids(fields) == [doc]
        tags = rows[0]["tags"]
        assert (tags if isinstance(tags, list) else tags.split(",")) == ["t1", "t2"]
        assert rows[1]["question"] == "plain"


def test_source_model_needs_something_to_point_at() -> None:
    with pytest.raises(ValueError, match="needs a document"):
        ExpectedSourceModel()
    assert ExpectedSourceModel(chunk_id="c").chunk_id == "c"


# --- repository -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_repository_round_trips_rule_fields_and_duplicates_them(
    db_session: AsyncSession,
) -> None:
    _user, org = await base._seed_org_and_user(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Rules")
    doc = uuid4()
    question = await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="q",
        expected_answer="a",
        rules={
            "expected_behavior": "answer",
            "required_facts": ["f"],
            "forbidden_content": ["x"],
            "weight": 3.0,
            "split": "dev",
            "expected_sources": [rules.ExpectedSource(doc, 2, "c1")],
        },
    )
    assert question.expected_sources == [
        {"document_id": str(doc), "page_number": 2, "chunk_id": "c1", "document_version_id": None}
    ]
    assert question.expected_document_id == doc and question.expected_page_number == 2
    updated = await _repo.update_evaluation_question(
        db_session,
        evaluation_question_id=question.id,
        evaluation_set_id=evset.id,
        clear_expected_document=True,
        clear_expected_page=True,
        rules={"split": None, "weight": None},
    )
    assert updated is not None
    assert updated.expected_sources is None and updated.split is None and updated.weight is None
    legacy = await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="legacy", expected_document_id=doc
    )
    assert legacy.expected_sources is not None  # remembered for a later delete
    copy = await _repo.duplicate_evaluation_set(
        db_session, evaluation_set_id=evset.id, organization_id=org.id, new_name="Copy"
    )
    assert copy is not None
    copied = {
        q.question: q
        for q in await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=copy.id)
    }
    assert copied["legacy"].expected_sources == legacy.expected_sources
    assert copied["q"].required_facts == ["f"] and copied["q"].forbidden_content == ["x"]


@pytest.mark.asyncio
async def test_import_stores_rule_fields_and_rejects_unknown_documents(
    db_session: AsyncSession,
) -> None:
    user, org = await base._seed_org_and_user(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Import")
    data = json.dumps(
        [
            {
                "question": "ok",
                "expected_document_id": str(document.id),
                "expected_page_number": 3,
                "split": "dev",
                "weight": 2,
                "tags": ["a", "b"],
                "required_facts": ["x"],
            },
            {"question": "unknown doc", "expected_document_id": str(uuid4())},
            {"question": "bad split", "split": "val"},
            "not an object",
        ]
    )
    imported, skipped, errors = await _repo.bulk_import_questions(
        db_session,
        evaluation_set_id=evset.id,
        raw_data=data,
        fmt="json",
        skip_duplicates=True,
        allowed_document_ids={document.id},
    )
    assert (imported, skipped) == (1, 0)
    assert len(errors) == 3
    assert any("expected document not found" in e for e in errors)
    stored = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=evset.id))[0]
    assert stored.split == "dev" and stored.weight == 2 and stored.required_facts == ["x"]
    assert stored.metadata_json == {"tags": ["a", "b"]}
    assert stored.expected_document_id == document.id
    assert stored.expected_sources is not None and stored.expected_sources[0]["page_number"] == 3
    assert await _repo.bulk_import_questions(
        db_session, evaluation_set_id=evset.id, raw_data="{", fmt="json", skip_duplicates=True
    ) == (
        0,
        0,
        [
            "JSON parse error: Expecting property name enclosed in double quotes: line 1 column 2 (char 1)"
        ],
    )


# --- HTTP -----------------------------------------------------------------------------------


async def _auth(db_session: AsyncSession, role: Any = base.OrganizationRole.admin) -> Any:
    user, org = await base._seed_org_and_user(db_session, role=role)
    headers = base._headers(token=base._token(user, org), org_id=str(org.id))
    return user, org, headers


@pytest.mark.asyncio
async def test_question_api_round_trips_the_rule_fields(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="API")
    await db_session.commit()
    created = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={
            "question": "How many days?",
            "expected_answer": "Twenty",
            "expected_sources": [
                {"document_id": str(document.id), "page_number": 2},
                {"page_number": 7},
            ],
            "expected_behavior": "answer",
            "required_facts": [" twenty days "],
            "forbidden_content": ["thirty"],
            "weight": 2.5,
            "split": "dev",
            "tags": ["leave"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["expected_behavior"] == "answer" and body["split"] == "dev"
    assert body["required_facts"] == ["twenty days"] and body["weight"] == 2.5
    assert body["expected_document_id"] == str(document.id)  # first source feeds the legacy field
    assert [s["page_number"] for s in body["expected_sources"]] == [2, 7]
    assert body["expected_sources"][0]["document_version_id"] is None  # no version yet
    question_id = body["evaluation_question_id"]

    # A legacy-only client keeps working and gets a one-element list.
    legacy = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "legacy", "expected_document_id": str(document.id)},
    )
    assert legacy.status_code == 201
    assert legacy.json()["expected_sources"][0]["document_id"] == str(document.id)
    assert legacy.json()["expected_behavior"] is None and legacy.json()["split"] is None

    patched = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={
            "split": None,
            "weight": 1.5,
            "expected_behavior": "clarify",
            "required_facts": [" a "],
            "forbidden_content": ["b"],
        },
    )
    assert patched.status_code == 200
    assert patched.json()["split"] is None and patched.json()["weight"] == 1.5
    assert patched.json()["expected_behavior"] == "clarify"
    assert patched.json()["required_facts"] == ["a"]
    assert patched.json()["forbidden_content"] == ["b"]
    cleared = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"required_facts": None},
    )
    assert cleared.json()["required_facts"] == []
    created_null = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "nulls", "required_facts": None, "forbidden_content": None},
    )
    assert created_null.status_code == 201 and created_null.json()["forbidden_content"] == []
    assert len(patched.json()["expected_sources"]) == 2  # untouched by a rules-only patch

    moved = await dataset_builder_client.patch(
        f"{BASE}/{evset.id}/questions/{question_id}",
        headers=headers,
        json={"expected_document_id": str(document.id)},
    )
    assert moved.status_code == 200
    assert [s["document_id"] for s in moved.json()["expected_sources"]] == [str(document.id)]
    assert moved.json()["expected_sources"][0]["page_number"] == 2  # the page it already had

    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "weight": 0},
    )
    assert bad.status_code == 422
    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "required_facts": [" "]},
    )
    assert bad.status_code == 422
    bad = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "forbidden_content": ["y" * 501]},
    )
    assert bad.status_code == 422


@pytest.mark.asyncio
async def test_a_source_in_another_organization_is_not_found(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    other_user, other_org, _ = await _auth(db_session)
    foreign = await base._seed_document(db_session, organization=other_org, uploader=other_user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Iso")
    await db_session.commit()
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "expected_sources": [{"document_id": str(foreign.id)}]},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_import_api_checks_documents_of_the_organization_only(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    other_user, other_org, _ = await _auth(db_session)
    mine = await base._seed_document(db_session, organization=org, uploader=user)
    foreign = await base._seed_document(db_session, organization=other_org, uploader=other_user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Imp")
    await db_session.commit()
    data = json.dumps(
        [
            {"question": "mine", "expected_document_id": str(mine.id), "split": "dev"},
            {"question": "theirs", "expected_document_id": str(foreign.id)},
            {"question": "nodoc"},
        ]
    )
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "json", "data": data}
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 2
    assert response.json()["validation_errors"] == ["Row 2: expected document not found"]
    csv_data = "question,split,weight\ncsv question,dev,2\n"
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/import", headers=headers, json={"format": "csv", "data": csv_data}
    )
    assert response.json()["imported"] == 1


@pytest.mark.asyncio
async def test_export_and_versions_round_trip_through_the_api(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Exp")
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="q1",
        expected_answer="a",
        expected_document_id=document.id,
        expected_page_number=1,
        rules={"split": "dev", "required_facts": ["f"], "weight": 2.0},
    )
    await db_session.commit()
    published = await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    assert published.status_code == 200
    # Edit after publishing: the version keeps what was published.
    question = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=evset.id))[
        0
    ]
    question.split = "test"
    question.required_facts = ["changed"]
    await db_session.commit()

    live = await dataset_builder_client.get(f"{BASE}/{evset.id}/export", headers=headers)
    assert live.status_code == 200
    assert json.loads(live.json()["data"])[0]["required_facts"] == ["changed"]
    version = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export",
        headers=headers,
        params={"version_number": published.json()["version_number"]},
    )
    row = json.loads(version.json()["data"])[0]
    assert row["split"] == "dev" and row["required_facts"] == ["f"] and row["weight"] == 2.0
    assert row["expected_sources"][0]["document_id"] == str(document.id)
    as_csv = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"format": "csv"}
    )
    assert as_csv.json()["format"] == "csv" and as_csv.json()["data"].startswith("question,")
    # Import what was exported into a second dataset.
    copy = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Copy")
    await db_session.commit()
    imported = await dataset_builder_client.post(
        f"{BASE}/{copy.id}/import",
        headers=headers,
        json={"format": "json", "data": version.json()["data"]},
    )
    assert imported.json() == {"imported": 1, "skipped_duplicates": 0, "validation_errors": []}
    stored = (await _repo.list_all_evaluation_questions(db_session, evaluation_set_id=copy.id))[0]
    assert (stored.split, stored.required_facts, stored.weight) == ("dev", ["f"], 2.0)

    missing = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"version_number": 99}
    )
    assert missing.status_code == 404
    bad_id = await dataset_builder_client.get(f"{BASE}/not-a-uuid/export", headers=headers)
    assert bad_id.status_code == 404


@pytest.mark.asyncio
async def test_export_of_a_version_published_before_snapshots_held_questions_conflicts(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    from sqlalchemy import select

    from app.models.evaluation import EvaluationDatasetVersion

    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Old")
    await _repo.create_evaluation_question(db_session, evaluation_set_id=evset.id, question="q")
    await db_session.commit()
    await dataset_builder_client.post(f"{BASE}/{evset.id}/publish", headers=headers)
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    version.snapshot = {"question_count": 1}
    await db_session.commit()
    response = await dataset_builder_client.get(
        f"{BASE}/{evset.id}/export", headers=headers, params={"version_number": 1}
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_export_is_scoped_to_the_organization(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, _org, headers = await _auth(db_session)
    _other_user, other_org, _ = await _auth(db_session)
    foreign = await _repo.create_evaluation_set(db_session, organization_id=other_org.id, name="F")
    await db_session.commit()
    response = await dataset_builder_client.get(f"{BASE}/{foreign.id}/export", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_validate_endpoint_reports_the_new_issue_types(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, headers = await _auth(db_session)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Val")
    await db_session.commit()
    empty = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    assert empty.json()["is_valid"] is False
    assert empty.json()["issues"][0]["issue_type"] == "empty_dataset"
    await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="gone", expected_document_id=document.id
    )
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="conflict",
        expected_answer="x",
        rules={"expected_behavior": "refuse"},
    )
    question = await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="lang"
    )
    question.question_language = "xx"
    document.status = "deleted"
    await db_session.commit()
    response = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    types = {issue["issue_type"] for issue in response.json()["issues"]}
    assert types == {"deleted_source", "behavior_conflict", "invalid_language"}


@pytest.mark.asyncio
async def test_validate_reports_documents_the_member_may_not_view(
    dataset_builder_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.services import dataset_health

    user, org, headers = await _auth(db_session, role=base.OrganizationRole.member)
    document = await base._seed_document(db_session, organization=org, uploader=user)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Acl")
    await _repo.create_evaluation_question(
        db_session, evaluation_set_id=evset.id, question="q", expected_document_id=document.id
    )
    await db_session.commit()

    async def deny(*_a: Any, **_k: Any) -> list[Any]:
        return []

    monkeypatch.setattr(dataset_health, "filter_authorized_documents", deny)
    response = await dataset_builder_client.get(f"{BASE}/{evset.id}/validate", headers=headers)
    assert [i["issue_type"] for i in response.json()["issues"]] == ["inaccessible_document"]


# --- workspace export and import (admin portability) ----------------------------------------


@pytest.mark.asyncio
async def test_workspace_export_and_import_carry_the_rule_fields(
    db_session: AsyncSession,
) -> None:
    from app.domains.admin.schemas.portability import (
        WorkspaceExportRequest,
        WorkspaceImportRequest,
    )
    from app.domains.admin.services.portability_service import WorkspacePortabilityService
    from tests.test_portability_service_cov2 import _org

    service = WorkspacePortabilityService()
    org_id, user_id = await _org(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org_id, name="Archive")
    await _repo.create_evaluation_question(
        db_session,
        evaluation_set_id=evset.id,
        question="q",
        expected_document_id=uuid4(),
        rules={
            "expected_behavior": "clarify",
            "required_facts": ["f"],
            "forbidden_content": ["x"],
            "weight": 2.0,
            "split": "dev",
        },
    )
    await db_session.flush()
    exported = await service.create_export_job(
        db_session,
        organization_id=org_id,
        actor_user_id=user_id,
        request=WorkspaceExportRequest(sections=["evaluation_datasets"]),
    )
    item = exported.artifact_json["sections"]["evaluation_datasets"]["items"][0]
    row = item["questions"][0]
    assert (row["expected_behavior"], row["split"], row["weight"]) == ("clarify", "dev", 2.0)
    assert row["required_facts"] == ["f"] and "expected_document_id" not in row
    # A second organization imports it; the document reference does not travel.
    target_org, target_user = await _org(db_session)
    item["name"] = "Archive imported"
    item["questions"].append(
        {"question": "bad", "split": "val", "weight": -1, "expected_behavior": "x"}
    )
    job = await service.create_import_job(
        db_session,
        organization_id=target_org,
        actor_user_id=target_user,
        request=WorkspaceImportRequest(artifact=exported.artifact_json, apply=True),
    )
    assert job.status != "validation_failed", job.validation_errors_json
    sets = await _repo.list_evaluation_sets(db_session, organization_id=target_org)
    imported = next(s for s in sets if s.name == "Archive imported")
    questions = {
        q.question: q
        for q in await _repo.list_all_evaluation_questions(
            db_session, evaluation_set_id=imported.id
        )
    }
    assert (questions["q"].split, questions["q"].weight) == ("dev", 2.0)
    assert (
        questions["q"].expected_behavior == "clarify"
        and questions["q"].expected_document_id is None
    )
    assert (
        questions["bad"].split,
        questions["bad"].weight,
        questions["bad"].expected_behavior,
    ) == (
        None,
        None,
        None,
    )


# --- remaining branches ---------------------------------------------------------------------


def test_odd_cells_and_sources_in_import_rows() -> None:
    doc = uuid4()
    assert dataset_io.parse_rule_fields({"required_facts": 5})[1]  # not a list or text
    assert dataset_io.parse_rule_fields({"expected_sources": "[]"}) == ({}, [])
    assert dataset_io.parse_rule_fields({"forbidden_content": []}) == ({}, [])
    fields, problems = dataset_io.parse_rule_fields(
        {
            "expected_sources": [
                {"document_id": str(doc)},
                {"document_id": str(doc), "page_number": 2},
            ]
        }
    )
    assert problems == [] and dataset_io.referenced_document_ids(fields) == [doc]


def test_snapshot_entries_with_bad_ids_build_nothing() -> None:
    from app.domains.evaluations.dataset_snapshot import question_from_entry

    set_id = uuid4()
    assert question_from_entry({"id": "nope", "question": "q"}, set_id) is None
    assert question_from_entry({"id": str(uuid4()), "question": 5}, set_id) is None
    built = question_from_entry(
        {"id": str(uuid4()), "question": "q", "expected_document_id": "nope", "metadata": 3}, set_id
    )
    assert built is not None and built.expected_document_id is None and built.metadata_json == {}


@pytest.mark.asyncio
async def test_validate_reports_a_stale_reference(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.services import dataset_health

    org, doc, current = uuid4(), uuid4(), uuid4()
    document = SimpleNamespace(
        id=doc, status="indexed", organization_id=org, current_version_id=current
    )

    async def load(_session: Any, _questions: Any) -> dict[Any, Any]:
        return {doc: document}

    monkeypatch.setattr(dataset_health, "load_reference_documents", load)
    stale = _q(expected_sources=[{"document_id": str(doc), "document_version_id": str(uuid4())}])
    issues = await dataset_health.validate_questions(
        db_session, organization_id=org, questions=[stale]
    )
    assert [i["issue_type"] for i in issues] == ["reference_stale"]
    assert dataset_health.failing_code(issues) is None  # reported as reference_missing in a run


@pytest.mark.asyncio
async def test_a_page_only_source_needs_no_document_check(
    dataset_builder_client: AsyncClient, db_session: AsyncSession
) -> None:
    _user, org, headers = await _auth(db_session)
    evset = await _repo.create_evaluation_set(db_session, organization_id=org.id, name="Pages")
    await db_session.commit()
    response = await dataset_builder_client.post(
        f"{BASE}/{evset.id}/questions",
        headers=headers,
        json={"question": "x", "expected_sources": [{"page_number": 3}]},
    )
    assert response.status_code == 201
    assert response.json()["expected_document_id"] is None
    assert response.json()["expected_page_number"] == 3
