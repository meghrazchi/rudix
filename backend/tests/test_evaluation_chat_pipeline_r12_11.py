"""Evaluation through the chat pipeline (1.2.0, R12-11): run config, setting overrides,
the chat-pipeline question path, routing, and token metrics. No database."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from test_evaluation_run_paths import ORG, _repo, _wire

from app.application.chat.pipeline.cache_state import AnswerCacheHit, CacheState
from app.application.chat.pipeline.context import (
    GenerationState,
    RetrievalState,
    VerificationState,
)
from app.application.chat.pipeline.errors import ChatPipelineError
from app.application.chat.pipeline.ledger import TokenLedger
from app.application.chat.transports import evaluation as evaluation_transport
from app.auth.models import AuthenticatedPrincipal
from app.core.config import Settings, settings
from app.core.token_profile import PROFILE_VALUES, explicit_settings
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.evaluations.services import setting_overrides as overrides_module
from app.domains.evaluations.services.evaluation_metrics_service import (
    EvaluationJudgeScores,
    EvaluationMetricsService,
)
from app.domains.evaluations.services.evaluation_token_metrics import summarize_token_metrics
from app.domains.evaluations.services.setting_overrides import (
    OVERRIDABLE_SETTINGS,
    SettingOverridesBusyError,
    apply_setting_overrides,
    validate_setting_overrides,
)
from app.workers import evaluation_tasks
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation import config as config_module
from app.workers.evaluation import pipeline_question
from app.workers.evaluation import run as run_module
from app.workers.evaluation.principal import EvaluationPrincipal
from app.workers.evaluation.question import EvaluationQuestionComputation
from app.workers.evaluation.target import RunContext, uses_chat_pipeline
from tests.ai_content_support import stub_ai_restriction

DOC = uuid4()
CHUNK = uuid4()


# -- setting overrides ---------------------------------------------------------------


def test_every_overridable_setting_exists() -> None:
    assert OVERRIDABLE_SETTINGS <= set(Settings.model_fields)


def test_validate_setting_overrides_accepts_typed_values() -> None:
    assert validate_setting_overrides(None) == {}
    assert validate_setting_overrides(
        {"CHAT_LEAN_PROMPT_ENABLED": "true", "chat_adaptive_verifier_sample_rate": 0.5}
    ) == {"chat_lean_prompt_enabled": True, "chat_adaptive_verifier_sample_rate": 0.5}


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ({"openai_api_key": "sk-x"}, "cannot be overridden"),
        ({"chat_adaptive_verifier_sample_rate": 2.0}, "invalid value"),
        ({"rerank_default_adapter": "unknown"}, "invalid value"),
        ({f"k{index}": True for index in range(33)}, "at most 32"),
    ],
)
def test_validate_setting_overrides_rejects(raw: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        validate_setting_overrides(raw)


def test_validate_setting_overrides_runs_the_cross_field_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rerank_api_url", None)
    before = settings.rerank_default_adapter
    with pytest.raises(ValueError, match="inconsistent") as raised:
        validate_setting_overrides({"rerank_default_adapter": "api"})
    assert "RERANK_API_URL" not in str(raised.value)
    # The process settings are untouched by the check.
    assert settings.rerank_default_adapter == before
    assert validate_setting_overrides({"rerank_default_adapter": "llm_listwise"}) == {
        "rerank_default_adapter": "llm_listwise"
    }


def test_validate_setting_overrides_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "evaluation_setting_overrides_enabled", False)
    with pytest.raises(ValueError, match="disabled"):
        validate_setting_overrides({"chat_lean_prompt_enabled": True})
    assert validate_setting_overrides({}) == {}


def test_validate_setting_overrides_needs_one_task_per_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "worker_pool_eval_pool", "threads")
    monkeypatch.setattr(settings, "worker_pool_eval_concurrency", 2)
    with pytest.raises(ValueError, match="one task per process"):
        validate_setting_overrides({"chat_lean_prompt_enabled": True})
    # A single thread runs one task at a time: overrides stay safe.
    monkeypatch.setattr(settings, "worker_pool_eval_concurrency", 1)
    assert validate_setting_overrides({"chat_lean_prompt_enabled": True}) == {
        "chat_lean_prompt_enabled": True
    }


def test_apply_setting_overrides_restores_and_locks() -> None:
    before = settings.chat_lean_prompt_enabled
    with apply_setting_overrides({}):
        pass
    with pytest.raises(RuntimeError, match="boom"):
        with apply_setting_overrides({"chat_lean_prompt_enabled": not before}):
            assert settings.chat_lean_prompt_enabled is (not before)
            with pytest.raises(SettingOverridesBusyError):
                with apply_setting_overrides({"chat_lean_prompt_enabled": before}):
                    pass  # pragma: no cover - never entered
            raise RuntimeError("boom")
    assert settings.chat_lean_prompt_enabled is before
    assert not overrides_module._lock.locked()


# -- run config ----------------------------------------------------------------------


def test_parse_pipeline_options_defaults_and_values(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = config_module._parse_run_config({})
    assert (parsed.pipeline, parsed.cache_mode, parsed.setting_overrides) == ("legacy", "cold", {})
    monkeypatch.setattr(settings, "evaluation_pipeline_default", "chat")
    assert config_module._parse_run_config({}).pipeline == "chat"
    parsed = config_module._parse_run_config(
        {
            "pipeline": "legacy",
            "cache_mode": "warm",
            "setting_overrides": {"chat_lean_prompt_enabled": True},
        }
    )
    assert parsed.pipeline == "legacy"
    assert parsed.cache_mode == "warm"
    assert parsed.setting_overrides == {"chat_lean_prompt_enabled": True}


@pytest.mark.parametrize(
    ("raw", "field"),
    [
        ({"pipeline": "fast"}, "pipeline"),
        ({"cache_mode": "hot"}, "cache_mode"),
        ({"setting_overrides": ["x"]}, "setting_overrides"),
        ({"setting_overrides": {"database_url": "x"}}, "setting_overrides"),
    ],
)
def test_parse_pipeline_options_rejects(raw: dict[str, Any], field: str) -> None:
    with pytest.raises(PermanentTaskError, match=field):
        config_module._parse_run_config(raw)


# -- token metrics -------------------------------------------------------------------


def _metrics(**overrides: Any) -> Any:
    base = EvaluationMetricsService().score_question(
        expected_document_id=None,
        expected_page_number=None,
        expected_answer=overrides.pop("expected_answer", "x"),
        generated_answer="x",
        not_found=overrides.pop("not_found", False),
        retrieved_chunks=[],
        selected_chunk_count=1,
        citation_count=1,
        citation_accuracy_score=1.0,
        latency_ms=overrides.pop("latency_ms", 10),
        cost_usd=overrides.pop("cost_usd", 0.01),
        token_input_count=overrides.pop("token_input_count", 100),
        token_output_count=overrides.pop("token_output_count", 20),
        options=EvaluationMetricsService.parse_metric_options({}),
    )
    return replace(base, **overrides)


def test_summarize_token_metrics() -> None:
    metrics = [
        _metrics(
            token_cached_count=40,
            llm_call_count=3,
            repair_applied=True,
            cache_hits={"answer": True, "retrieval": False, "rewrite": True},
            latency_ms=100,
        ),
        _metrics(
            token_cached_count=0,
            llm_call_count=5,
            repair_applied=False,
            cache_hits={"answer": False, "retrieval": False, "rewrite": True},
            latency_ms=300,
            expected_answer=None,
            not_found=True,
        ),
    ]
    summary = summarize_token_metrics(metrics, success_count=2)
    assert summary["tokens_per_question"] == 120.0
    assert summary["token_input_count_per_question"] == 100.0
    assert summary["token_output_count_per_question"] == 20.0
    assert summary["token_cached_count_per_question"] == 20.0
    assert summary["token_cached_count_total"] == 40
    assert summary["llm_call_count_total"] == 8
    assert summary["llm_calls_per_question"] == 4.0
    assert summary["repair_rate"] == 0.5
    assert summary["cache_hit_rates"] == {"answer": 0.5, "retrieval": 0.0, "rewrite": 1.0}
    assert summary["cost_usd_per_question"] == 0.01
    assert summary["refusal_accuracy_score"] == 1.0
    assert summary["latency_ms_p95"] == 300.0


def test_summarize_token_metrics_legacy_and_empty() -> None:
    legacy = summarize_token_metrics([_metrics()], success_count=1)
    assert legacy["llm_calls_per_question"] is None
    assert legacy["llm_call_count_total"] is None
    assert legacy["repair_rate"] is None
    assert legacy["cache_hit_rates"] is None
    assert legacy["refusal_accuracy_score"] is None
    empty = summarize_token_metrics([], success_count=0)
    assert empty["tokens_per_question"] is None
    assert empty["latency_ms_p95"] is None
    summary = EvaluationMetricsService().summarize_run(
        metrics=[_metrics(llm_call_count=2)], total_questions=1, success_count=1, failure_count=0
    )
    assert summary["llm_calls_per_question"] == 2.0


# -- the chat-pipeline question path ---------------------------------------------------


def _config(**overrides: Any) -> Any:
    raw = {"selected_document_ids": [str(DOC)], "rerank": False, "top_k": 3}
    raw.update(overrides)
    return config_module._parse_run_config(raw)


def _chunk() -> RetrievedChunk:
    return RetrievedChunk(
        document_id=DOC,
        chunk_id=CHUNK,
        filename="a.pdf",
        page_number=1,
        text="Employees receive twenty days of annual leave.",
        similarity_score=0.9,
        original_rank=1,
        rerank_score=0.8,
        rerank_rank=1,
        final_rank=1,
    )


def _fake_ctx(*, not_found: bool = False, repair: bool = False, retry: int = 0) -> Any:
    ledger = TokenLedger()
    ledger.record("retrieve", "openai", "emb", 10, 0)
    ledger.record("rerank", "openai", "m", 50, 5, cost_usd=Decimal("0.001"))
    ledger.record("generate", "openai", "m", 200, 30, cached_tokens=64, cost_usd=Decimal("0.01"))
    if repair:
        ledger.record("answer_repair", "openai", "small", 40, 20, cost_usd=Decimal("0.0005"))
    generation = GenerationState(
        answer="I could not find this information." if not_found else "Twenty days.",
        not_found=not_found,
        citations=[]
        if not_found
        else [
            ChatCitationResponse(
                document_id=str(DOC),
                chunk_id=str(CHUNK),
                filename="a.pdf",
                page_number=1,
                text_snippet="Employees receive twenty days",
            )
        ],
        llm_model="m",
        llm_provider="openai",
        llm_result=SimpleNamespace(retry_count=retry, used_fallback_parser=False),  # type: ignore[arg-type]
    )
    retrieval = RetrievalState(
        retrieved_chunks=[_chunk()],
        selected_chunks=[] if not_found else [_chunk()],
        rerank_applied=True,
        embedding_model="emb",
    )
    cache = CacheState(retrieval_hit=True)
    cache.answer_hit = AnswerCacheHit(kind="exact", original_generated_at=None)  # type: ignore[arg-type]
    return SimpleNamespace(
        generation=generation,
        verification=VerificationState(confidence_score=0.8, confidence_category="high"),
        retrieval=retrieval,
        ledger=ledger,
        cache=cache,
        latencies_ms={"total": 12},
        degradations=[],
        config=SimpleNamespace(token_profile="economy"),
    )


def _principal() -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(uuid4()), organization_id=str(ORG), roles=["admin"], auth_provider="evaluation"
    )


async def _ask(
    monkeypatch: pytest.MonkeyPatch, ctx: Any, *, config: Any = None, expected_doc: Any = DOC
) -> Any:
    seen: dict[str, Any] = {}

    async def _transport(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return ctx

    monkeypatch.setattr(evaluation_transport, "run_evaluation_query", _transport)
    computed = await pipeline_question._evaluate_question_chat_pipeline_async(
        question_text="How much leave?",
        expected_answer="Twenty days.",
        expected_document_id=expected_doc,
        expected_page_number=1 if expected_doc is not None else None,
        principal=_principal(),
        evaluation_run_id=uuid4(),
        usage_user_id=None,
        config=config or _config(),
        request_id="r",
    )
    return computed, seen


@pytest.mark.asyncio
async def test_setting_overrides_keep_answers_out_of_the_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _config(
        cache_mode="warm", setting_overrides={"chat_answer_repair_model_enabled": True}
    )

    _, seen = await _ask(monkeypatch, _fake_ctx(), config=config)

    assert seen["cache_mode"] == "warm"
    assert seen["store_answer"] is False


@pytest.mark.asyncio
async def test_chat_pipeline_question_reads_the_ledger(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _judge(**_: Any) -> EvaluationJudgeScores:
        return EvaluationJudgeScores(
            faithfulness_score=0.9, answer_relevance_score=0.7, provider="llm_judge"
        )

    monkeypatch.setattr(evaluation_tasks, "_evaluate_with_llm_judge_async", _judge)
    config = _config(
        cache_mode="warm",
        metric_options={"faithfulness": True, "answer_relevance": True},
    )

    computed, seen = await _ask(monkeypatch, _fake_ctx(repair=True), config=config)

    assert seen["cache_mode"] == "warm"
    assert seen["store_answer"] is True
    assert seen["payload"].document_ids == [str(DOC)]
    assert seen["payload"].top_k == 3 and seen["payload"].rerank is False
    assert seen["session_factory"] is evaluation_tasks.SessionLocal
    details = computed.details
    assert details["pipeline"] == "chat"
    assert details["cache_mode"] == "warm"
    # The variant the question was answered with.
    assert details["token_profile"] == "economy"
    assert details["token_settings"] == {
        name: getattr(settings, name) if name in explicit_settings() else value
        for name, value in sorted(PROFILE_VALUES["economy"].items())
    }
    assert details["token_input_count"] == 300
    assert details["token_output_count"] == 55
    assert details["token_cached_count"] == 64
    assert details["llm_call_count"] == 4
    assert details["repair_applied"] is True
    assert details["cache_hits"] == {"answer": True, "retrieval": True, "rewrite": False}
    assert details["cost_usd"] == pytest.approx(0.0115)
    assert set(details["stage_costs"]) == {"retrieve", "rerank", "generate", "answer_repair"}
    assert computed.metrics.llm_call_count == 4
    assert computed.metrics.token_cached_count == 64
    assert computed.metrics.cost_usd == pytest.approx(0.0115)
    assert computed.faithfulness_score == 0.9
    assert computed.answer_relevance_score == 0.7
    assert computed.citation_accuracy_score == 1.0
    assert computed.retrieval_score == 1.0


@pytest.mark.asyncio
async def test_chat_pipeline_question_not_found_and_regeneration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    computed, _ = await _ask(monkeypatch, _fake_ctx(not_found=True, retry=1), expected_doc=None)
    assert computed.retrieval_score == 0.9  # no expected source: the top similarity
    assert computed.details["not_found"] is True
    assert computed.details["citations"] == []
    assert computed.details["repair_applied"] is True
    assert computed.citation_accuracy_score is None


@pytest.mark.asyncio
async def test_chat_pipeline_question_judge_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _judge(**_: Any) -> Any:
        raise TimeoutError("judge")

    monkeypatch.setattr(evaluation_tasks, "_evaluate_with_llm_judge_async", _judge)
    ctx = _fake_ctx()
    ctx.generation.llm_result = None
    ctx.retrieval.retrieved_chunks = []
    computed, _ = await _ask(
        monkeypatch,
        ctx,
        config=_config(metric_options={"faithfulness": True}, selected_document_ids=[]),
        expected_doc=None,
    )
    assert computed.metrics.judge_error == "TimeoutError"
    assert computed.details["repair_applied"] is False
    assert computed.retrieval_score is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code"),
    [
        (
            ChatPipelineError(code="document_not_found", status_code=404, message="m"),
            "document_not_found",
        ),
        (
            HTTPException(status_code=403, detail="Principal identity context is invalid"),
            "chat_pipeline_refused",
        ),
    ],
)
async def test_chat_pipeline_refusal_is_a_safe_error(
    monkeypatch: pytest.MonkeyPatch, error: Exception, code: str
) -> None:
    async def _transport(**_: Any) -> Any:
        raise error

    monkeypatch.setattr(evaluation_transport, "run_evaluation_query", _transport)
    with pytest.raises(RuntimeError) as raised:
        await pipeline_question._evaluate_question_chat_pipeline_async(
            question_text="q",
            expected_answer=None,
            expected_document_id=None,
            expected_page_number=None,
            principal=_principal(),
            evaluation_run_id=uuid4(),
            usage_user_id=None,
            config=_config(),
        )
    assert str(raised.value) == code


# -- routing and the run -------------------------------------------------------------


def test_uses_chat_pipeline_only_on_the_live_index() -> None:
    principal = EvaluationPrincipal(principal=_principal(), usage_user_id=None)
    ctx = SimpleNamespace(pipeline_principal=principal)
    assert uses_chat_pipeline(ctx, "v1")  # type: ignore[arg-type]
    assert not uses_chat_pipeline(ctx, f"eval-{uuid4().hex}-t0")  # type: ignore[arg-type]
    assert not uses_chat_pipeline(SimpleNamespace(pipeline_principal=None), "v1")  # type: ignore[arg-type]


def _computation(details: dict[str, Any]) -> EvaluationQuestionComputation:
    metrics = _metrics(llm_call_count=2, repair_applied=False)
    return EvaluationQuestionComputation(
        generated_answer="x",
        retrieval_score=1.0,
        faithfulness_score=1.0,
        citation_accuracy_score=1.0,
        answer_relevance_score=1.0,
        metrics=metrics,
        latency_ms=1,
        details=details,
    )


@pytest.mark.asyncio
async def test_run_uses_the_chat_pipeline_with_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(
        config={
            "pipeline": "chat",
            "cache_mode": "warm",
            "setting_overrides": {"chat_lean_prompt_enabled": True},
        }
    )
    principal = EvaluationPrincipal(principal=_principal(), usage_user_id=None)
    calls: list[dict[str, Any]] = []

    async def _resolve(_session: Any, **kwargs: Any) -> EvaluationPrincipal:
        calls.append({"resolve": kwargs})
        return principal

    async def _chat_question(**kwargs: Any) -> EvaluationQuestionComputation:
        calls.append({"lean": settings.chat_lean_prompt_enabled, **kwargs})
        return _computation({"status": "completed", "pipeline": "chat"})

    _wire(monkeypatch, repo, _evaluate_question_chat_pipeline_async=_chat_question)
    monkeypatch.setattr(run_module, "resolve_evaluation_principal", _resolve)
    monkeypatch.setattr(settings, "chat_lean_prompt_enabled", False)
    run_id = uuid4()

    result = await evaluation_tasks._run_evaluation_async(str(run_id), user_id=None)

    assert calls[0]["resolve"]["evaluation_run_id"] == run_id
    assert calls[0]["resolve"]["user_id"] is None
    question_calls = calls[1:]
    assert len(question_calls) == 3
    assert all(call["lean"] is True for call in question_calls)
    assert all(call["principal"] is principal.principal for call in question_calls)
    assert all(call["config"].cache_mode == "warm" for call in question_calls)
    assert settings.chat_lean_prompt_enabled is False
    summary = result["metrics_summary"]
    assert summary["evaluation_pipeline"] == {
        "pipeline": "chat",
        "dataset_type": "rag",
        "cache_mode": "warm",
        "setting_overrides": {"chat_lean_prompt_enabled": True},
    }
    assert summary["llm_calls_per_question"] == 2.0


@pytest.mark.asyncio
async def test_legacy_run_records_its_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    stub_ai_restriction(monkeypatch)
    repo = _repo()
    _wire(monkeypatch, repo)
    result = await evaluation_tasks._run_evaluation_async(str(uuid4()))
    completed = [r for r in repo.results if r["details"]["status"] == "completed"]
    assert completed and all(r["details"]["pipeline"] == "legacy" for r in completed)
    assert result["metrics_summary"]["evaluation_pipeline"]["pipeline"] == "legacy"
    assert result["metrics_summary"]["llm_calls_per_question"] is None


@pytest.mark.asyncio
async def test_run_retries_while_overrides_are_held(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(config={"setting_overrides": {"chat_lean_prompt_enabled": True}})
    _wire(monkeypatch, repo)
    with apply_setting_overrides({"chat_adaptive_rewrite_enabled": True}):
        with pytest.raises(TransientTaskError, match="overrides are in use"):
            await evaluation_tasks._run_evaluation_async(str(uuid4()))


def test_run_context_defaults_to_the_legacy_path() -> None:
    ctx = RunContext(
        parsed_run_id=uuid4(),
        evaluation_run_id="r",
        owner_organization_id=ORG,
        request_id=None,
        organization_id=None,
        user_id=None,
        run_config=_config(),
        llm_service=None,
        questions=[],
        document_ids=[],
    )
    assert ctx.pipeline_principal is None
    assert isinstance(ctx.parsed_run_id, UUID)


@pytest.mark.asyncio
async def test_chat_pipeline_question_without_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    computed, _ = await _ask(monkeypatch, _fake_ctx())
    assert computed.metrics.judge_used is False
    assert computed.metrics.judge_error is None
