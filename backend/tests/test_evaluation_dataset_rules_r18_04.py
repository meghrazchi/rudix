"""Question rule fields (R18-04): helpers, import and export, builder API, versions, tenancy."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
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
