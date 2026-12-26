"""Dataset rules for runs on engine v2 (R18-04): reference health and validation at plan time."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.services.dataset_health import (
    failing_code,
    reference_of,
    validate_questions,
)
from app.domains.quality_gates.services.dataset_rules import REFUSAL_DRAFT, REFUSAL_SPLIT
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.evaluation import (
    EvaluationDatasetVersion,
    EvaluationQuestion,
)
from app.models.organization import Organization
from tests.evaluation_pinned_support import (
    _items,
    _publish,
    _questions,
    _repo,
    _run,
    _second_document,
    _setup,
    _start,
)
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401


@pytest.mark.asyncio
async def test_a_question_whose_document_is_gone_is_reported_not_scored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(db_session, monkeypatch)
    other = await _second_document(db_session, org_id)
    run = await _run(db_session, run_id)
    questions = await _questions(db_session, run)
    await _repo.update_evaluation_question(
        db_session,
        evaluation_question_id=questions["q3"].id,
        evaluation_set_id=run.evaluation_set_id,
        expected_document_id=other.id,
    )
    other.status = DocumentStatus.deleted.value
    await db_session.commit()
    result = await _start(run_id)
    assert result["status"] == "completed" and result["outcome"] == "passed"
    run = await _run(db_session, run_id)
    items = {i.evaluation_question_id: i for i in await _items(db_session, run_id)}
    missing = items[questions["q3"].id]
    assert (missing.status, missing.error_code) == ("skipped", "reference_missing")
    assert sorted(i.status for i in items.values()) == ["scored", "scored", "skipped"]
    assert run.summary["run"]["items"]["reference_missing"] == 1
    assert run.items_errored == 0
    assert run.summary["run"]["pinned"]["reference_missing"] == [str(questions["q3"].id)]
    # No result row exists for the skipped item: it is not a miss.
    assert missing.id not in {r.run_item_id for r in (await _results(db_session, run_id))}


async def _results(session: AsyncSession, run_id: str) -> list[Any]:
    from app.models.evaluation import EvaluationResult

    rows = await session.execute(
        select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
    )
    return list(rows.scalars().all())


@pytest.mark.asyncio
async def test_a_run_where_every_reference_is_gone_fails_with_that_code(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org_id, doc_id = await _setup(db_session, monkeypatch, ["q1", "q2"])
    document = await db_session.get(Document, doc_id)
    assert document is not None
    document.status = DocumentStatus.deleted.value
    await db_session.commit()
    result = await _start(run_id)
    assert result["status"] == "failed"
    assert (await _run(db_session, run_id)).error_code == "reference_missing"


@pytest.mark.asyncio
async def test_the_document_id_survives_the_foreign_key_set_null(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, doc_id = await _setup(db_session, monkeypatch, ["q1"])
    run = await _run(db_session, run_id)
    question = (await _questions(db_session, run))["q1"]
    question.expected_document_id = None  # what ON DELETE SET NULL does
    await db_session.commit()
    document = await db_session.get(Document, doc_id)
    assert document is not None
    document.status = DocumentStatus.deleted.value
    await db_session.commit()
    issues = await validate_questions(
        db_session, organization_id=document.organization_id, questions=[question]
    )
    assert [i["issue_type"] for i in issues] == ["deleted_source"]
    # The id stayed in expected_sources, so the run still reports it.
    assert question.expected_sources[0]["document_id"] == str(doc_id)


def test_reference_health_unit() -> None:
    org = uuid4()
    doc_id, version = uuid4(), uuid4()

    def question(**kw: Any) -> Any:
        base = {
            "expected_document_id": None,
            "expected_page_number": None,
            "expected_answer": "a",
            "expected_sources": None,
        }
        return SimpleNamespace(**{**base, **kw})

    def document(**kw: Any) -> Any:
        base = {"status": "indexed", "organization_id": org, "current_version_id": None}
        return SimpleNamespace(**{**base, **kw})

    legacy = question(expected_document_id=doc_id)
    assert reference_of(legacy, {doc_id: document()}, org).run_outcome is None
    assert reference_of(legacy, {}, org).run_outcome == "reference_missing"
    assert reference_of(legacy, {doc_id: document(status="deleted")}, org).missing
    assert reference_of(legacy, {doc_id: document(organization_id=uuid4())}, org).foreign
    versioned = question(
        expected_sources=[{"document_id": str(doc_id), "document_version_id": str(version)}]
    )
    assert (
        reference_of(versioned, {doc_id: document(current_version_id=version)}, org).stale is False
    )
    assert reference_of(versioned, {doc_id: document(current_version_id=uuid4())}, org).stale
    assert reference_of(question(), {}, org).run_outcome is None
    assert reference_of(question(expected_page_number=3), {}, org).run_outcome is None


# --- validation at plan time ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_duplicate_questions_fail_the_run_at_plan_time(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["same", "Same "])
    result = await _start(run_id)
    assert result["status"] == "failed"
    assert (await _run(db_session, run_id)).error_code == "dataset_duplicate_questions"
    assert await _items(db_session, run_id) == []


@pytest.mark.asyncio
async def test_an_empty_split_fails_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["q1"], {"split": "dev"})
    await _start(run_id)
    assert (await _run(db_session, run_id)).error_code == "dataset_empty"


@pytest.mark.asyncio
async def test_invalid_language_and_rule_conflicts_fail_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["q1"])
    run = await _run(db_session, run_id)
    (await _questions(db_session, run))["q1"].question_language = "xx"
    await db_session.commit()
    await _start(run_id)
    assert (await _run(db_session, run_id)).error_code == "dataset_invalid_language"

    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["q1"])
    run = await _run(db_session, run_id)
    (await _questions(db_session, run))["q1"].expected_behavior = "refuse"
    await db_session.commit()
    await _start(run_id)
    assert (await _run(db_session, run_id)).error_code == "dataset_invalid_rules"


@pytest.mark.asyncio
async def test_a_document_of_another_organization_fails_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["q1"])
    other_org = Organization(name="Other", slug=f"other-{uuid4().hex[:8]}")
    db_session.add(other_org)
    await db_session.flush()
    run = await _run(db_session, run_id)
    first = (await db_session.execute(select(Document))).scalars().first()
    assert first is not None
    foreign = Document(
        organization_id=other_org.id,
        uploaded_by_user_id=first.uploaded_by_user_id,
        filename="foreign.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.indexed.value,
    )
    db_session.add(foreign)
    await db_session.flush()
    question = (await _questions(db_session, run))["q1"]
    question.expected_sources = [{"document_id": str(foreign.id), "page_number": 1}]
    await db_session.commit()
    await _start(run_id)
    assert (await _run(db_session, run_id)).error_code == "dataset_inaccessible_documents"


def test_failing_code_priority() -> None:
    assert failing_code([]) is None
    assert failing_code([{"issue_type": "deleted_source"}]) is None  # an item outcome instead
    assert (
        failing_code([{"issue_type": "invalid_language"}, {"issue_type": "duplicate"}])
        == "dataset_duplicate_questions"
    )


# --- quality gate ---------------------------------------------------------------------------

from tests import test_quality_gate_f149 as gate_base  # noqa: E402
from tests.test_quality_gates_api_cov import BASE as GATE_BASE  # noqa: E402
from tests.test_quality_gates_api_cov import _gate  # noqa: E402

gate_client = gate_base.gate_client


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("marker", "refused"),
    [
        ({}, False),
        ({"dataset_draft": False, "dataset_split": "test"}, False),
        ({"dataset_draft": True, "dataset_split": "test"}, True),
        ({"dataset_draft": False, "dataset_split": "dev"}, True),
        ({"dataset_draft": False, "dataset_split": "all"}, True),
    ],
)
async def test_a_gate_refuses_draft_and_dev_runs(
    gate_client: Any, db_session: AsyncSession, marker: dict[str, Any], refused: bool
) -> None:
    user, org = await gate_base._make_org_user(db_session)
    headers = gate_base._headers(user, org)
    evaluation_set = await _repo.create_evaluation_set(
        db_session, organization_id=org.id, name="Gate set"
    )
    run = await _repo.create_evaluation_run(
        db_session,
        evaluation_set_id=evaluation_set.id,
        organization_id=org.id,
        status="completed",
        config={"metrics_summary": {"faithfulness_score": 0.9}, **marker},
    )
    gate = await _gate(db_session, user, org, {"faithfulness_score_min": 0.5})
    response = await gate_client.post(
        f"{GATE_BASE}/{gate.id}/runs", json={"evaluation_run_id": str(run.id)}, headers=headers
    )
    if refused:
        assert response.status_code == 422
        assert response.json()["detail"] in (REFUSAL_DRAFT, REFUSAL_SPLIT)
    else:
        assert response.status_code == 201


# --- config, hash and snapshot edge cases ----------------------------------------------------


def test_run_config_parses_allow_draft_and_split() -> None:
    from app.workers.base_task import PermanentTaskError
    from app.workers.evaluation.config import _parse_run_config

    default = _parse_run_config({})
    assert (default.allow_draft, default.split) == (False, "test")
    parsed = _parse_run_config({"allow_draft": True, "split": "all"})
    assert (parsed.allow_draft, parsed.split) == (True, "all")
    with pytest.raises(PermanentTaskError, match="allow_draft"):
        _parse_run_config({"allow_draft": "yes"})
    with pytest.raises(PermanentTaskError, match="split"):
        _parse_run_config({"split": "val"})


def test_the_question_hash_only_changes_with_rule_fields_that_are_set() -> None:
    from app.workers.evaluation.engine.plan import question_hash

    doc = uuid4()
    legacy = EvaluationQuestion(question="q", expected_answer="a", expected_document_id=doc)
    folded = EvaluationQuestion(
        question="q",
        expected_answer="a",
        expected_document_id=doc,
        expected_sources=[{"document_id": str(doc), "page_number": None}],
    )
    assert question_hash(legacy) == question_hash(folded)  # a backfilled question is unchanged
    several = EvaluationQuestion(
        question="q",
        expected_answer="a",
        expected_document_id=doc,
        expected_sources=[{"document_id": str(doc)}, {"page_number": 3}],
    )
    with_rule = EvaluationQuestion(question="q", expected_answer="a", expected_document_id=doc)
    with_rule.required_facts = ["f"]
    assert len({question_hash(legacy), question_hash(several), question_hash(with_rule)}) == 3


@pytest.mark.asyncio
async def test_a_snapshot_with_a_broken_entry_cannot_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(
        db_session, monkeypatch, ["q1"], config={"allow_draft": False}
    )
    run = await _run(db_session, run_id)
    await _publish(db_session, run, org_id)
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    version.snapshot = {**version.snapshot, "questions": [{"id": "broken"}]}
    await db_session.commit()
    await _start(run_id)
    assert (await _run(db_session, run_id)).error_code == "dataset_snapshot_unavailable"
