"""Edge paths of the judge, comparison and usage code (R18-06 to R18-08)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core import llm_call_tracing
from app.core.llm_call_tracing import build_llm_call_trace
from app.domains.ai.profile.service import default_model_for_provider
from app.domains.evaluations.comparison.report import (
    QuestionData,
    RunData,
    changed_questions,
)
from app.domains.evaluations.comparison.stats import paired_difference
from app.domains.evaluations.judge import METRIC_CORRECTNESS
from app.domains.evaluations.judge.rubrics import RUBRICS, JudgeInput, Limits, build_prompt
from app.domains.evaluations.judge.service import CacheWrite
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.domains.evaluations.repositories.comparison import ComparisonRepository
from app.domains.evaluations.repositories.judge import JudgeRepository
from app.domains.evaluations.services import calibration
from app.domains.evaluations.services.evaluation_usage import (
    EVALUATION_MODEL_CALL_EVENT,
    evaluation_run_key,
)
from app.domains.evaluations.services.item_review import (
    ReviewConflictError,
    record_review,
    reviewed_metrics,
)
from app.domains.evaluations.services.run_comparison import (
    ComparisonInvalidError,
    ComparisonNotFoundError,
    changed_items,
    compare_runs,
    pin_reference_run,
    reference_comparison,
)
from app.models.evaluation import EvaluationResult
from app.models.evaluation_judge import EvaluationJudgeCalibration
from app.workers.evaluation import tasks as evaluation_tasks
from app.workers.evaluation.engine import item as item_module
from app.workers.evaluation.engine import judging
from app.workers.evaluation.pipeline_question import PIPELINE_CHAT
from tests.evaluation_judge_support import ScriptedJudge
from tests.evaluation_pinned_support import _items, _publish, _repo, _run, _setup, _start


def test_langfuse_groups_the_calls_of_one_run() -> None:
    trace = build_llm_call_trace(
        operation="chat",
        provider="openai",
        model="m",
        organization_id=None,
        input_tokens=1,
        output_tokens=1,
    )
    run_id, item_id = str(uuid4()), str(uuid4())
    client = MagicMock()
    llm_call_tracing._send(client, replace(trace, evaluation_run_id=run_id, run_item_id=item_id))
    sent = client.trace.call_args.kwargs
    assert sent["session_id"] == f"evaluation-run:{run_id}"
    assert sent["metadata"]["evaluation_run_item_id"] == item_id


def test_small_helpers() -> None:
    assert default_model_for_provider("openai")
    assert evaluation_run_key(EVALUATION_MODEL_CALL_EVENT, {"calibration_id": "c"}, "f") is None
    unpaired = QuestionData(question_hash="h")

    def data() -> RunData:
        return RunData(uuid4(), uuid4(), None, {}, {UUID(int=1): unpaired})

    assert changed_questions(data(), data()) == []
    block = paired_difference(
        [1.0],
        [0.0],
        [1.0],
        config=StatsConfig(resamples=10),
        tolerance=0.0,
        permutations=10,
        key="k",
    )
    assert block["ci"] is None
    skipped = paired_difference(
        [1.0] * 30,
        [0.0] * 30,
        [1.0] * 30,
        config=StatsConfig(resamples=10, max_work=1),
        tolerance=0.0,
        permutations=10,
        key="k",
    )
    assert skipped["ci"] is None and skipped["ci_skipped"]
    prompt = build_prompt(
        RUBRICS[METRIC_CORRECTNESS],
        JudgeInput(question="q", answer="a", required_facts=("fact one",)),
        boundary="b",
        limits=Limits(1, 100, 100),
    )
    assert "Required facts" in prompt and "Expected answer" not in prompt
    calls = [SimpleNamespace(task_type="chat"), SimpleNamespace(task_type="evaluation_judge")]
    chat = SimpleNamespace(details={"pipeline": PIPELINE_CHAT})
    assert item_module._unbooked_calls(chat, calls) == calls[1:]  # type: ignore[arg-type]
    assert item_module._parse_user("not-a-uuid") is None
    assert item_module._parse_user(None) is None


async def test_repositories_handle_empty_and_duplicate_input(db_session: AsyncSession) -> None:
    org = uuid4()
    judge = JudgeRepository()
    assert await judge.cached(db_session, organization_id=org, digests=[]) == {}
    write = CacheWrite("d" * 64, "relevance", "v", "m", {"score": 1.0})
    stored = await judge.put_cached(db_session, organization_id=org, writes=[write, write])
    assert stored == [write]
    assert (
        await ComparisonRepository().question_texts(
            db_session, evaluation_set_id=uuid4(), question_ids=[]
        )
        == {}
    )


def test_calibration_task_runs_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[Any, ...]] = []

    async def fake(organization_id: UUID, **kwargs: Any) -> dict[str, Any]:
        seen.append((organization_id, kwargs["user_id"], kwargs["calibration_id"]))
        return {}

    monkeypatch.setattr(calibration, "run_calibration", fake)
    org, user = uuid4(), uuid4()
    evaluation_tasks.calibrate_evaluation_judge.run(str(org), "c", user_id=str(user))
    evaluation_tasks.calibrate_evaluation_judge.run(str(org), "c")
    assert seen == [(org, user, "c"), (org, None, "c")]


async def test_calibration_counts_unreadable_verdicts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, org_id, _ = await _setup(db_session, monkeypatch)
    await calibration.add_example(
        db_session,
        organization_id=org_id,
        created_by_id=None,
        question="q",
        answer="a",
        human_scores={"relevance": 1},
    )
    await db_session.commit()
    factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    await calibration.run_calibration(
        org_id, session_factory=factory, provider_factory=ScriptedJudge(lambda request: "junk")
    )
    row = (await db_session.execute(select(EvaluationJudgeCalibration))).scalar_one()
    assert row.agreement["judge_errors"] == 1 and row.agreement["metrics"] == {}


@pytest.mark.isolation
async def test_review_and_comparison_edges(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, first, org_id, _ = await _setup(
        db_session, monkeypatch, questions=["q1"], config={"metric_options": {}}
    )
    await _publish(db_session, await _run(db_session, first), org_id)
    assert (await _start(first))["status"] == "completed"
    run = await _run(db_session, first)
    set_id = run.evaluation_set_id
    item = (await _items(db_session, first))[0]
    review: dict[str, Any] = {
        "organization_id": org_id,
        "run_id": UUID(first),
        "item_id": item.id,
        "metric": "relevance",
        "score": 1.0,
        "reason": "r",
        "reviewer_id": None,
    }

    # Without a stored summary the review is saved and nothing is recomputed into the run.
    config = {k: v for k, v in run.config.items() if k != "metrics_summary"}
    run.config = config
    await db_session.commit()
    await record_review(db_session, **review)
    await db_session.commit()
    assert "metrics_summary" not in (await _run(db_session, first)).config
    reviewed = await reviewed_metrics(db_session, organization_id=org_id, run_id=UUID(first))
    block = reviewed[0]["metrics"]["relevance"]
    assert block["overrides"] == 1 and block["ci"] is None
    assert "faithfulness" not in reviewed[0]["metrics"]

    pin: dict[str, Any] = {"organization_id": org_id, "evaluation_set_id": set_id, "user_id": None}
    assert await pin_reference_run(db_session, run_id=None, **pin) is None
    with pytest.raises(ComparisonNotFoundError):
        await pin_reference_run(db_session, run_id=uuid4(), **pin)
    await pin_reference_run(db_session, run_id=UUID(first), **pin)
    await db_session.commit()
    own = await reference_comparison(db_session, organization_id=org_id, run_id=UUID(first))
    assert own is None
    page = await changed_items(db_session, organization_id=org_id, run_id=UUID(first))
    assert page == {"items": [], "next_after_question_id": None}

    other_set = await _repo.create_evaluation_run(
        db_session, evaluation_set_id=uuid4(), status="completed", config={}
    )
    other_set.organization_id = org_id
    empty = await _repo.create_evaluation_run(
        db_session, evaluation_set_id=set_id, status="completed", config={}
    )
    empty.organization_id = org_id
    await db_session.commit()
    with pytest.raises(ComparisonNotFoundError):
        await pin_reference_run(db_session, run_id=other_set.id, **pin)
    with pytest.raises(ComparisonInvalidError):
        await compare_runs(db_session, organization_id=org_id, run_id=empty.id)
    result = await db_session.get(EvaluationResult, (await _result_id(db_session, first)))
    assert result is not None

    # A run like the reference stores a comparison without a regression.
    twin = await _repo.create_evaluation_run(
        db_session,
        evaluation_set_id=set_id,
        status="queued",
        config={"run_engine": "v2", "metric_options": {}},
    )
    await db_session.commit()
    await _start(str(twin.id))
    compared = await reference_comparison(db_session, organization_id=org_id, run_id=twin.id)
    assert compared is not None and compared["regressions"] == []
    draft = await _run(db_session, str(twin.id))
    draft.config = {**draft.config, "dataset_draft": True}
    await db_session.commit()
    with pytest.raises(ComparisonInvalidError, match="draft"):
        await pin_reference_run(db_session, run_id=twin.id, **pin)

    errored = await _items(db_session, first)
    errored[0].status = "errored"
    await db_session.commit()
    with pytest.raises(ReviewConflictError):
        await record_review(db_session, **review)


async def _result_id(session: AsyncSession, run_id: str) -> UUID:
    query = select(EvaluationResult.id).where(EvaluationResult.evaluation_run_id == UUID(run_id))
    return (await session.execute(query)).scalar_one()


async def test_runs_of_different_datasets_are_not_compared(monkeypatch: pytest.MonkeyPatch) -> None:
    record = {"retrieval": {"hit_rate_at_k": 1.0}}
    loaded = [
        RunData(
            uuid4(),
            uuid4(),
            None,
            {},
            {uuid4(): QuestionData(question_hash="h", records=[record])},
        )
        for _ in range(2)
    ]

    async def load(self: Any, session: Any, **kwargs: Any) -> RunData:
        return loaded.pop(0)

    async def get_run(self: Any, session: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(evaluation_set_id=uuid4(), config={})

    monkeypatch.setattr(ComparisonRepository, "load", load)
    monkeypatch.setattr(ComparisonRepository, "get_run", get_run)
    with pytest.raises(ComparisonInvalidError, match="different datasets"):
        await compare_runs(
            MagicMock(), organization_id=uuid4(), run_id=uuid4(), reference_run_id=uuid4()
        )


async def test_a_lost_claim_books_nothing(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lost(*args: Any, **kwargs: Any) -> bool:
        return False

    booked: list[str] = []
    monkeypatch.setattr(item_module._items, "finish", lost)
    monkeypatch.setattr(item_module, "record_item", lambda status, **kw: booked.append(status))
    _, run_id, _, _ = await _setup(db_session, monkeypatch, questions=["q1"])
    await _start(run_id)
    assert booked == []


async def test_a_refusal_is_not_judged() -> None:
    from app.workers.evaluation.question import EvaluationQuestionComputation

    computed = MagicMock(spec=EvaluationQuestionComputation)
    computed.details = {"not_found": True}
    computed.faithfulness_score = computed.answer_relevance_score = 0.0
    ctx = MagicMock()
    ctx.run_config.metric_options.as_dict.return_value = {}
    monkeypatched = MagicMock(return_value="kept")
    original, judging.replace = judging.replace, monkeypatched
    try:
        result, writes = await judging.judge_computation(ctx, None, MagicMock(), computed)
    finally:
        judging.replace = original
    assert (result, writes) == ("kept", [])
    sources = monkeypatched.call_args.kwargs["details"]["score_source"]
    assert set(sources.values()) == {"heuristic"}


async def test_a_chat_run_compares_the_judge_with_the_chat_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = MagicMock()
    session.__aenter__.return_value = session
    seen: dict[str, Any] = {}

    async def no_run(*args: Any, **kwargs: Any) -> None:
        return None

    async def chat_profile(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(provider_type="p", base_model="chat-model")

    async def resolve(*args: Any, **kwargs: Any) -> str:
        seen.update(kwargs)
        return "config"

    monkeypatch.setattr(judging, "judge_metrics_of", lambda ctx: ("relevance",))
    monkeypatch.setattr(judging, "is_agent_run", lambda ctx: False)
    monkeypatch.setattr(judging, "facade", lambda: SimpleNamespace(SessionLocal=lambda: session))
    monkeypatch.setattr(judging._control, "get", no_run)
    monkeypatch.setattr(judging, "run_executor_name", lambda ctx: judging.EXECUTOR_CHAT_PIPELINE)
    monkeypatch.setattr(judging, "resolve_task_profile", chat_profile)
    monkeypatch.setattr(judging, "resolve_judge_config", resolve)
    assert await judging.prepare_judge(MagicMock()) == "config"
    assert seen["answer_model"] == ("p", "chat-model")
