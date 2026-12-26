"""Dataset rules for runs on engine v2 (R18-04): pinned snapshots, drafts, splits,
reference health and validation at plan time."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.evaluation import (
    EvaluationDatasetVersion,
)
from tests.evaluation_pinned_support import (
    _items,
    _publish,
    _questions,
    _repo,
    _run,
    _setup,
    _start,
)
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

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
    assert gate_refusal_reason(run.config, status="completed") is not None


def test_gate_refusal_reasons() -> None:
    from app.domains.quality_gates.services.dataset_rules import gate_refusal_reason

    def reason(config: dict[str, Any]) -> str | None:
        return gate_refusal_reason(config, status="completed")

    assert reason({}) is None  # runs before R18-04 carry no marker
    assert reason({"dataset_draft": False, "dataset_split": "test"}) is None
    assert "draft" in str(reason({"dataset_draft": True}))
    assert "test split" in str(reason({"dataset_split": "dev"}))
    assert "test split" in str(reason({"dataset_split": "all"}))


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
