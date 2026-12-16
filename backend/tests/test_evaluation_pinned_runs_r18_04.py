"""Dataset rules for runs on engine v2 (R18-04): pinned snapshots, drafts, splits,
reference health and validation at plan time."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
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
    EvaluationRun,
    EvaluationRunItem,
)
from app.models.organization import Organization
from app.workers.evaluation.engine.entry import drive
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_repo = EvaluationRepository()


async def _setup(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    questions: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[Env, str, UUID, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session, questions or ["q1", "q2", "q3"], config={"run_engine": "v2", **(config or {})}
    )
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    return env, run_id, org_id, doc_id


async def _run(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _items(session: AsyncSession, run_id: str) -> list[EvaluationRunItem]:
    rows = await session.execute(
        select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == UUID(run_id))
    )
    return list(rows.scalars().all())


async def _questions(session: AsyncSession, run: EvaluationRun) -> dict[str, EvaluationQuestion]:
    rows = await session.execute(
        select(EvaluationQuestion).where(
            EvaluationQuestion.evaluation_set_id == run.evaluation_set_id
        )
    )
    return {q.question: q for q in rows.scalars().all()}


async def _publish(session: AsyncSession, run: EvaluationRun, org_id: UUID) -> None:
    await _repo.publish_evaluation_set(
        session,
        evaluation_set_id=run.evaluation_set_id,
        organization_id=org_id,
        published_by_id=None,
    )
    await session.commit()


async def _start(run_id: str) -> dict[str, Any]:
    return await drive(run_id, request_id=None, organization_id=None, user_id=None)


# --- snapshot pinning ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_published_version_is_pinned_and_edits_do_not_change_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(
        db_session, monkeypatch, config={"allow_draft": False}
    )
    run = await _run(db_session, run_id)
    await _publish(db_session, run, org_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    await _start(run_id)  # plans only
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    questions = await _questions(db_session, run)
    # Edit, add and republish while the run is in flight: none of it reaches the run.
    questions["q3"].question = "q3 edited"
    questions["q1"].expected_answer = "Something else entirely."
    await _repo.create_evaluation_question(
        db_session, evaluation_set_id=run.evaluation_set_id, question="brand new"
    )
    await db_session.commit()
    await _publish(db_session, run, org_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    result = await _start(run_id)
    assert result["status"] == "completed" and result["outcome"] == "passed"
    run = await _run(db_session, run_id)
    assert run.dataset_version_id == version.id
    assert run.fingerprint["dataset_version"] == version.version_number
    assert run.items_total == 3
    assert {i.status for i in await _items(db_session, run_id)} == {"scored"}
    pinned = run.summary["run"]["pinned"]
    assert pinned["source"] == "snapshot" and pinned["draft"] is False
    assert pinned["dataset_version_number"] == version.version_number
    assert run.config["dataset_draft"] is False and run.config["dataset_split"] == "test"


@pytest.mark.asyncio
async def test_a_snapshot_holds_the_questions_with_every_rule_field(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(db_session, monkeypatch, ["q1"])
    run = await _run(db_session, run_id)
    question = (await _questions(db_session, run))["q1"]
    question.expected_behavior = "answer"
    question.required_facts = ["twenty days"]
    question.forbidden_content = ["thirty days"]
    question.weight = 2.0
    question.split = "dev"
    await db_session.commit()
    await _publish(db_session, run, org_id)
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    entry = version.snapshot["questions"][0]
    assert version.snapshot["snapshot_format"] == 2
    assert (entry["expected_behavior"], entry["required_facts"], entry["weight"]) == (
        "answer",
        ["twenty days"],
        2.0,
    )
    assert entry["split"] == "dev" and entry["forbidden_content"] == ["thirty days"]
    assert entry["expected_sources"][0]["document_id"] == entry["expected_document_id"]


@pytest.mark.asyncio
async def test_the_pin_survives_a_newer_version_published_between_slices(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(
        db_session, monkeypatch, ["q1", "q2"], config={"allow_draft": False}
    )
    run = await _run(db_session, run_id)
    await _publish(db_session, run, org_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    await _start(run_id)
    first = (await _run(db_session, run_id)).dataset_version_id
    await _publish(db_session, run, org_id)  # version 2
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    await _start(run_id)
    run = await _run(db_session, run_id)
    assert run.dataset_version_id == first
    assert run.summary["run"]["pinned"]["dataset_version_number"] == 1


@pytest.mark.asyncio
async def test_a_version_without_questions_falls_back_to_the_live_questions(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(
        db_session, monkeypatch, ["q1", "q2"], config={"allow_draft": False}
    )
    run = await _run(db_session, run_id)
    await _publish(db_session, run, org_id)
    version = (await db_session.execute(select(EvaluationDatasetVersion))).scalar_one()
    version.snapshot = {"name": "old", "question_count": 2}  # published before R18-04
    await db_session.commit()
    result = await _start(run_id)
    assert result["status"] == "completed"
    assert (await _run(db_session, run_id)).summary["run"]["pinned"]["source"] == "live_fallback"


@pytest.mark.asyncio
async def test_a_deleted_question_makes_the_pinned_version_unrunnable(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, org_id, _doc = await _setup(
        db_session, monkeypatch, ["q1", "q2"], config={"allow_draft": False}
    )
    run = await _run(db_session, run_id)
    await _publish(db_session, run, org_id)
    await _repo.delete_evaluation_question(
        db_session,
        evaluation_question_id=(await _questions(db_session, run))["q2"].id,
        evaluation_set_id=run.evaluation_set_id,
    )
    await db_session.commit()
    result = await _start(run_id)
    assert result["status"] == "failed"
    assert (await _run(db_session, run_id)).error_code == "dataset_snapshot_unavailable"
    assert await _items(db_session, run_id) == []


# --- drafts ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_draft_dataset_needs_allow_draft(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, config={"allow_draft": False})
    result = await _start(run_id)
    assert result["status"] == "failed"
    run = await _run(db_session, run_id)
    assert run.error_code == "dataset_not_published"
    assert await _items(db_session, run_id) == []


@pytest.mark.asyncio
async def test_a_draft_run_is_marked_and_a_gate_refuses_it(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.quality_gates.services.dataset_rules import gate_refusal_reason

    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, ["q1"])
    result = await _start(run_id)
    assert result["status"] == "completed"
    run = await _run(db_session, run_id)
    assert run.config["dataset_draft"] is True
    assert run.summary["run"]["pinned"]["draft"] is True
    assert run.fingerprint["dataset_version"] is None
    assert gate_refusal_reason(run.config) is not None


def test_gate_refusal_reasons() -> None:
    from app.domains.quality_gates.services.dataset_rules import gate_refusal_reason

    assert gate_refusal_reason({}) is None  # runs before R18-04 carry no marker
    assert gate_refusal_reason({"dataset_draft": False, "dataset_split": "test"}) is None
    assert "draft" in str(gate_refusal_reason({"dataset_draft": True}))
    assert "test split" in str(gate_refusal_reason({"dataset_split": "dev"}))
    assert "test split" in str(gate_refusal_reason({"dataset_split": "all"}))


# --- splits ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(("split", "expected"), [(None, 2), ("test", 2), ("dev", 1), ("all", 3)])
async def test_the_split_filters_the_questions(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, split: str | None, expected: int
) -> None:
    config: dict[str, Any] = {} if split is None else {"split": split}
    _env, run_id, _org, _doc = await _setup(db_session, monkeypatch, config=config)
    run = await _run(db_session, run_id)
    questions = await _questions(db_session, run)
    questions["q2"].split = "dev"
    questions["q3"].split = "test"
    await db_session.commit()
    await _start(run_id)
    run = await _run(db_session, run_id)
    assert len(await _items(db_session, run_id)) == expected
    assert run.summary["run"]["pinned"]["excluded_by_split"] == 3 - expected
    assert run.config["dataset_split"] == (split or "test")


@pytest.mark.asyncio
async def test_the_split_is_part_of_what_a_run_measured(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    hashes = []
    for split in ("test", "dev"):
        _env, run_id, _org, _doc = await _setup(
            db_session, monkeypatch, ["q1", "q2"], config={"split": split}
        )
        run = await _run(db_session, run_id)
        (await _questions(db_session, run))["q1"].split = "dev"
        await db_session.commit()
        await _start(run_id)
        hashes.append((await _run(db_session, run_id)).config_hash)
    assert hashes[0] != hashes[1]


# --- reference health -----------------------------------------------------------------------


async def _second_document(db_session: AsyncSession, org_id: UUID) -> Document:
    source = (
        (await db_session.execute(select(Document).where(Document.organization_id == org_id)))
        .scalars()
        .first()
    )
    assert source is not None
    document = Document(
        organization_id=org_id,
        uploaded_by_user_id=source.uploaded_by_user_id,
        filename="other.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.indexed.value,
    )
    db_session.add(document)
    await db_session.commit()
    return document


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
