"""Executors on run engine v2 (R18-03): identity (executor, fingerprint, config hash), trials,
parity with the single task engine, evaluation settings reaching the calls."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.generation_determinism import active_determinism
from app.core.result_cache_bypass import namespace_bypassed
from app.domains.evaluations.executors import ExecutionTarget, get_executor
from app.domains.evaluations.fingerprint import (
    differing_fields,
    parse_fingerprint,
)
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.models.evaluation import EvaluationResult, EvaluationRun, EvaluationRunItem
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.config import _parse_run_config, resolve_comparison_targets
from app.workers.evaluation.engine import entry
from app.workers.evaluation.engine.identity import build_run_fingerprint
from app.workers.evaluation.engine.trials import trials_summary
from app.workers.evaluation.run import _load_context
from app.workers.evaluation.target import _compute_question
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()


async def _env(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    questions: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session, questions or ["q1", "q2"], config=config
    )
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    run.config = {**run.config, "run_engine": "v2"}
    await db_session.commit()
    return env, run_id, org_id


async def _ctx(run_id: str) -> Any:
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    return ctx


async def _run(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _drive(run_id: str) -> dict[str, Any]:
    return await entry.drive(run_id, request_id=None, organization_id=None, user_id=None)


# --- identity ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_records_executor_fingerprint_and_config_hash(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _env(db_session, monkeypatch)
    assert (await _drive(run_id))["status"] == "completed"
    run = await _run(env.session, run_id)
    assert run.executor == "legacy_rag"
    fingerprint = parse_fingerprint(run.fingerprint)
    assert run.config_hash == fingerprint.digest()
    assert fingerprint.executor == "legacy_rag"
    assert fingerprint.answer_model and fingerprint.embedding_model
    assert fingerprint.index_generation == settings.document_index_version
    assert fingerprint.retrieval_settings_hash is not None
    # R18-06: the seeded run judges, with this rubric set.
    assert fingerprint.judge_prompt_version == "judge-1"
    # Not knowable yet: stated as null, never guessed.
    assert fingerprint.rag_profile_version is None
    assert fingerprint.dataset_version is None


@pytest.mark.asyncio
async def test_fingerprint_is_stable_for_one_config_and_changes_with_a_field(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unused, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    targets = resolve_comparison_targets(ctx.run_config)
    first = build_run_fingerprint(ctx, targets, dataset_version=3)
    again = build_run_fingerprint(ctx, targets, dataset_version=3)
    assert first == again and first.digest() == again.digest()
    assert first.dataset_version == 3

    def changed(**values: Any) -> Any:
        return replace(ctx, run_config=replace(ctx.run_config, **values))

    assert (
        build_run_fingerprint(changed(top_k=ctx.run_config.top_k + 1), targets, dataset_version=3)
        != first
    )
    assert differing_fields(
        first, build_run_fingerprint(changed(rerank=False), targets, dataset_version=3)
    ) == ["retrieval_settings_hash"]
    assert build_run_fingerprint(ctx, targets, dataset_version=4).digest() != first.digest()
    assert (
        build_run_fingerprint(
            replace(
                ctx, resolved_profile=ctx.resolved_profile.model_copy(update={"base_model": "m2"})
            ),
            targets,
            dataset_version=3,
        ).digest()
        != first.digest()
    )
    warm = build_run_fingerprint(changed(cache_mode="warm"), targets, dataset_version=3)
    assert warm.retrieval_settings_hash != first.retrieval_settings_hash
    # Trials repeat the same measurement: they do not change what is measured.
    assert (
        build_run_fingerprint(changed(trials=3), targets, dataset_version=3).digest()
        == first.digest()
    )


@pytest.mark.asyncio
async def test_fingerprint_judge_and_chat_executor(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unused, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    targets = resolve_comparison_targets(ctx.run_config)
    judged = replace(
        ctx,
        run_config=replace(
            ctx.run_config,
            metric_options=replace(
                ctx.run_config.metric_options,
                faithfulness_enabled=True,
                judge_model_name="judge-x",
            ),
        ),
    )
    assert build_run_fingerprint(judged, targets, dataset_version=None).judge_model == "judge-x"
    default_judge = build_run_fingerprint(ctx, targets, dataset_version=None).judge_model
    assert default_judge == build_run_fingerprint(ctx, targets, dataset_version=None).answer_model
    off = replace(
        ctx,
        run_config=replace(
            ctx.run_config,
            metric_options=replace(
                ctx.run_config.metric_options,
                faithfulness_enabled=False,
                answer_relevance_enabled=False,
            ),
        ),
    )
    assert build_run_fingerprint(off, targets, dataset_version=None).judge_model is None
    chat = replace(ctx, pipeline_principal=object())
    assert build_run_fingerprint(chat, targets, dataset_version=None).executor == "chat_pipeline"


@pytest.mark.asyncio
async def test_set_identity_is_scoped_to_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _env(db_session, monkeypatch)
    await _control.set_identity(
        env.session,
        organization_id=uuid4(),
        run_id=UUID(run_id),
        executor="chat_pipeline",
        fingerprint={"executor": "chat_pipeline"},
        config_hash="x" * 64,
    )
    await env.session.commit()
    run = await _run(env.session, run_id)
    assert run.executor is None and run.config_hash is None


# --- config --------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [0, -1, 99, "2", True, 1.5])
def test_trials_must_be_a_bounded_integer(bad: Any) -> None:
    with pytest.raises(PermanentTaskError, match="trials"):
        _parse_run_config({"trials": bad})


def test_trials_and_executor_are_read_from_the_config() -> None:
    assert _parse_run_config({}).trials == 1
    assert _parse_run_config({"trials": 3}).trials == 3
    assert _parse_run_config({"executor": "chat_pipeline"}).pipeline == "chat"
    assert _parse_run_config({"executor": "legacy_rag", "pipeline": "chat"}).pipeline == "legacy"
    assert _parse_run_config({"executor": "agent_task"}).executor == "agent_task"
    with pytest.raises(PermanentTaskError, match="executor"):
        _parse_run_config({"executor": "nope"})


@pytest.mark.asyncio
@pytest.mark.parametrize("executor", ["agent_task", "chat_pipeline"])
async def test_an_executor_that_does_not_fit_the_dataset_is_refused(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, executor: str
) -> None:
    config = {"executor": executor}
    if executor == "chat_pipeline":
        # A question-answer set cannot ask for the agent executor; an agent set cannot ask
        # for a question pipeline (checked below with the dataset type).
        config = {"executor": "agent_task"}
    _unused, run_id, _ = await _env(db_session, monkeypatch, config=config)
    with pytest.raises(PermanentTaskError, match="executor"):
        await _ctx(run_id)


# --- trials --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_trials_create_items_per_trial_and_vary_the_seed(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _env(db_session, monkeypatch, config={"trials": 2})
    seen: list[tuple[str, int | None, bool, float | None]] = []

    async def record(question: str) -> None:
        determinism = active_determinism()
        seen.append(
            (
                question,
                determinism.seed if determinism else None,
                namespace_bypassed("query_embedding"),
                determinism.temperature if determinism else None,
            )
        )

    env.retrieval.on_call = record
    result = await _drive(run_id)
    assert result["status"] == "completed"
    run = await _run(env.session, run_id)
    assert run.items_total == 4
    items = (
        (
            await env.session.execute(
                select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == UUID(run_id))
            )
        )
        .scalars()
        .all()
    )
    assert sorted(item.trial for item in items) == [0, 0, 1, 1]
    base = settings.evaluation_seed
    assert sorted(seen) == [
        ("q1", base, True, 0.0),
        ("q1", base + 1, True, 0.0),
        ("q2", base, True, 0.0),
        ("q2", base + 1, True, 0.0),
    ]
    results = (
        (
            await env.session.execute(
                select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
            )
        )
        .scalars()
        .all()
    )
    assert sorted((r.details["trial"], r.details["execution"]["seed"]) for r in results) == [
        (0, base),
        (0, base),
        (1, base + 1),
        (1, base + 1),
    ]
    assert {r.details["executor"] for r in results} == {"legacy_rag"}
    trials = run.summary["run"]["trials"]
    assert trials["count"] == 2 and trials["score_stddev"] == 0.0
    assert run.summary["question_total_count"] == 4
    assert run.config["engine_state"]["trials"] == 2


def test_trials_summary_reports_the_spread_between_trials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.workers.evaluation.engine import trials as trials_module

    monkeypatch.setattr(
        trials_module,
        "metrics_of",
        lambda details: SimpleNamespace(as_dict=lambda: details["metrics"]) if details else None,
    )
    question = uuid4()
    good = {"metrics": {"citation_accuracy_score": 1.0}}
    bad = {"metrics": {"citation_accuracy_score": 0.5}}
    rows = [
        (0, question, "scored", good),
        (0, question, "scored", bad),
        (0, uuid4(), "scored", good),
        (0, uuid4(), "errored", None),
    ]
    assert trials_summary(1, rows) == {"count": 1, "score_stddev": None}
    assert trials_summary(2, rows)["score_stddev"] == 0.25
    assert trials_summary(2, [(0, question, "scored", good)])["score_stddev"] is None


# --- parity --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_legacy_rag_gives_the_same_result_as_the_single_task_path(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unused, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    question = ctx.questions[0]
    target = ExecutionTarget(index_version=settings.document_index_version)
    old = await _compute_question(
        ctx,
        question=question,
        index_version=target.index_version,
        retrieval_service=None,
        offload_blocking=False,
    )
    result = await get_executor("legacy_rag").execute(
        ctx, question, target, evaluation_tasks_settings(ctx)
    )
    assert result.ok and result.computation is not None
    new = result.computation

    def stable(computation: Any) -> dict[str, Any]:
        details = {
            key: value
            for key, value in computation.details.items()
            if key not in {"latencies_ms", "metrics", "executor", "execution"}
        }
        metrics = {k: v for k, v in computation.details["metrics"].items() if k != "latency_ms"}
        return {
            "answer": computation.generated_answer,
            "retrieval_score": computation.retrieval_score,
            "faithfulness": computation.faithfulness_score,
            "citation_accuracy": computation.citation_accuracy_score,
            "relevance": computation.answer_relevance_score,
            "details": details,
            "metrics": metrics,
        }

    assert stable(new) == stable(old)
    assert "executor" not in old.details and new.details["executor"] == "legacy_rag"
    assert result.tokens.input_tokens == new.metrics.token_input_count
    assert result.selected_chunks == new.details["selected_chunks"]


def evaluation_tasks_settings(ctx: Any) -> Any:
    from app.domains.evaluations.executors import settings_for_item

    return settings_for_item(ctx, trial=0)


@pytest.mark.asyncio
async def test_the_single_task_path_does_not_pin_the_evaluation_settings(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    seen: list[Any] = []

    async def record(question: str) -> None:
        seen.append((active_determinism(), namespace_bypassed("query_embedding")))

    env.retrieval.on_call = record
    await _compute_question(
        ctx,
        question=ctx.questions[0],
        index_version=settings.document_index_version,
        retrieval_service=None,
        offload_blocking=False,
    )
    assert seen == [(None, False)]


@pytest.mark.asyncio
async def test_identity_is_written_once(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _env(db_session, monkeypatch)
    kwargs: dict[str, Any] = {"organization_id": org_id, "run_id": UUID(run_id)}
    await _control.set_identity(
        env.session, executor="legacy_rag", fingerprint={"a": 1}, config_hash="a" * 64, **kwargs
    )
    await _control.set_identity(
        env.session, executor="chat_pipeline", fingerprint={"a": 2}, config_hash="b" * 64, **kwargs
    )
    await env.session.commit()
    run = await _run(env.session, run_id)
    assert (run.executor, run.config_hash, run.fingerprint) == ("legacy_rag", "a" * 64, {"a": 1})


def test_options_that_would_not_measure_what_they_say_are_refused() -> None:
    with pytest.raises(PermanentTaskError, match="warm"):
        _parse_run_config({"trials": 2, "cache_mode": "warm"})
    assert _parse_run_config({"trials": 1, "cache_mode": "warm"}).cache_mode == "warm"
    profile = {"chunking_profile_config": {"strategy": "x"}}
    with pytest.raises(PermanentTaskError, match="chunking targets"):
        _parse_run_config({"executor": "chat_pipeline", **profile})
    with pytest.raises(PermanentTaskError, match="chunking targets"):
        _parse_run_config(
            {"executor": "chat_pipeline", "comparison_targets": [{"label": "t", **profile}]}
        )
    assert _parse_run_config({"executor": "legacy_rag", **profile}).executor == "legacy_rag"
    assert _parse_run_config({"pipeline": "chat", **profile}).pipeline == "chat"


@pytest.mark.asyncio
async def test_chat_pipeline_fingerprint_leaves_out_what_it_did_not_use(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unused, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    targets = resolve_comparison_targets(ctx.run_config)
    ctx.prompt_template_metadata = {"version_number": 4}
    legacy = build_run_fingerprint(ctx, targets, dataset_version=None)
    assert legacy.answer_model and legacy.prompt_template_version == 4
    chat = build_run_fingerprint(
        replace(ctx, pipeline_principal=object()), targets, dataset_version=None
    )
    assert chat.executor == "chat_pipeline"
    assert chat.answer_model is None and chat.prompt_template_version is None
    assert chat.judge_model == legacy.judge_model


def test_errored_agent_tasks_score_zero_for_their_question() -> None:
    from app.workers.evaluation.engine.agent_summary import agent_summary_parts

    good, failed, other = uuid4(), uuid4(), uuid4()
    score = {
        "success": True, "failure_reasons": [], "tool_precision": 1.0, "tool_recall": 1.0,
        "unnecessary_calls": 0, "tool_call_count": 1, "steps": 1, "tokens": 1, "cost_usd": 0.0,
        "grounded": True, "citation_accuracy": 1.0, "refusal_correct": None, "facts_found": 1,
        "facts_total": 1, "forbidden_called": [],
    }  # fmt: skip
    rows: list[Any] = [
        (0, good, "scored", {"agent_score": score}),
        (0, failed, "errored", None),
        (0, other, "skipped", None),
    ]
    keys, question_scores = agent_summary_parts(rows, errored=1)
    assert question_scores == {str(good): 1.0, str(failed): 0.0}
    assert keys["agent_task_count"] == 2 and keys["agent_task_failed_count"] == 1
