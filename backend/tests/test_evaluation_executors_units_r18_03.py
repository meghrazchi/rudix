"""Executor interface (R18-03): determinism scope, request seed, wire payload, error typing,
registry and settings. No database."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.application.chat.pipeline.errors import ChatPipelineError
from app.core.config import settings
from app.core.generation_determinism import (
    GenerationDeterminism,
    active_determinism,
    current_seed,
    deterministic_generation,
)
from app.core.result_cache_bypass import namespace_bypassed
from app.domains.ai.providers import default_capability_registry
from app.domains.ai.providers.errors import ProviderTimeoutError
from app.domains.ai.providers.openai.streaming import build_chat_payload
from app.domains.ai.providers.openai.wire import (
    LOCAL_FEATURES,
    OPENAI_FEATURES,
    openai_features_for,
)
from app.domains.ai.providers.protocols import ChatCompletionRequest
from app.domains.chat.services.llm_service import (
    PermanentLLMServiceError,
    TransientLLMServiceError,
)
from app.domains.evaluations.executors import (
    EXECUTOR_AGENT_TASK,
    EXECUTOR_CHAT_PIPELINE,
    EXECUTOR_LEGACY_RAG,
    EXECUTOR_NAMES,
    ExecutionSettings,
    ExecutionTarget,
    QuestionSnapshot,
    get_executor,
    snapshot_of,
)
from app.domains.evaluations.executors.base import ExecutorBase, execution_scope, ledger_of
from app.domains.evaluations.executors.chat_pipeline import ChatPipelineExecutor
from app.domains.evaluations.executors.errors import ExecutorFailure, classify_error
from app.domains.evaluations.executors.registry import (
    item_executor_name,
    run_executor_name,
    settings_for_item,
)
from app.domains.evaluations.executors.types import ExecutionResult, QuestionExecutor

# --- determinism scope ---------------------------------------------------------------------


def test_scope_is_inactive_outside_a_block() -> None:
    assert active_determinism() is None
    assert current_seed() is None


def test_scope_sets_temperature_and_seed_and_restores() -> None:
    with deterministic_generation(temperature=0.0, seed=7) as value:
        assert value == GenerationDeterminism(0.0, 7)
        assert current_seed() == 7
    assert active_determinism() is None


def test_request_takes_the_seed_and_temperature_only_inside_the_block() -> None:
    outside = ChatCompletionRequest(prompt="p", temperature=0.7)
    assert outside.seed is None and outside.temperature == 0.7
    with deterministic_generation(seed=11):
        inside = ChatCompletionRequest(prompt="p", temperature=0.7)
    assert inside.seed == 11 and inside.temperature == 0.0
    explicit = ChatCompletionRequest(prompt="p", seed=3)
    assert explicit.seed == 3


# --- provider wire -------------------------------------------------------------------------


def test_openai_payload_sends_the_seed_where_supported() -> None:
    request = ChatCompletionRequest(prompt="p", seed=5)
    payload = build_chat_payload(request, model="m", json_mode=True, features=OPENAI_FEATURES)
    assert payload["seed"] == 5 and payload["temperature"] == 0.0
    no_seed = build_chat_payload(
        ChatCompletionRequest(prompt="p"), model="m", json_mode=True, features=OPENAI_FEATURES
    )
    assert "seed" not in no_seed


@pytest.mark.parametrize(
    "features",
    [LOCAL_FEATURES, openai_features_for("https://gateway.example.test/v1")],
)
def test_endpoints_that_may_reject_unknown_parameters_get_no_seed(features: Any) -> None:
    payload = build_chat_payload(
        ChatCompletionRequest(prompt="p", seed=5), model="m", json_mode=True, features=features
    )
    assert "seed" not in payload


def test_platform_openai_keeps_the_seed() -> None:
    assert openai_features_for(None).seed is True
    assert openai_features_for("https://api.openai.com/v1").seed is True


def test_capability_registry_states_seed_support() -> None:
    assert default_capability_registry.provider_capabilities("openai").supports_seed is True
    assert default_capability_registry.provider_capabilities("anthropic").supports_seed is False


# --- error typing --------------------------------------------------------------------------


def test_classify_unwraps_the_cause_of_a_generic_error() -> None:
    transient = RuntimeError("llm_generation_failed")
    transient.__cause__ = TransientLLMServiceError("x")
    permanent = RuntimeError("llm_generation_failed")
    permanent.__cause__ = PermanentLLMServiceError("x")
    assert classify_error(transient).transient is True
    assert classify_error(permanent).code == "provider_error"
    assert classify_error(RuntimeError("boom")).code == "item_failed"
    assert classify_error(ProviderTimeoutError("t")).transient is True


def test_executor_failure_carries_its_safe_code() -> None:
    error = classify_error(ExecutorFailure("invalid_agent_task"))
    assert (error.code, error.transient) == ("invalid_agent_task", False)
    assert classify_error(ExecutorFailure("busy", transient=True)).transient is True


@pytest.mark.parametrize(("status", "transient"), [(429, True), (503, True), (404, False)])
def test_chat_pipeline_refusal_keeps_its_code(status: int, transient: bool) -> None:
    exc = RuntimeError("generation_failed")
    exc.__cause__ = ChatPipelineError(code="generation_failed", status_code=status, message="m")
    error = ChatPipelineExecutor().classify(exc)
    assert (error.code, error.transient) == ("generation_failed", transient)
    assert ChatPipelineExecutor().classify(RuntimeError("x")).code == "item_failed"


# --- registry and settings -----------------------------------------------------------------


def _ctx(**values: Any) -> Any:
    base: dict[str, Any] = {
        "dataset_type": "rag",
        "pipeline_principal": None,
        "run_config": SimpleNamespace(cache_mode="cold"),
    }
    return SimpleNamespace(**{**base, **values})


def test_run_and_item_executor_names() -> None:
    assert run_executor_name(_ctx()) == EXECUTOR_LEGACY_RAG
    assert run_executor_name(_ctx(pipeline_principal=object())) == EXECUTOR_CHAT_PIPELINE
    assert run_executor_name(_ctx(dataset_type="agent_task")) == EXECUTOR_AGENT_TASK
    chat = _ctx(pipeline_principal=object())
    assert item_executor_name(chat, "v1") == EXECUTOR_CHAT_PIPELINE
    # A re-ingested comparison target keeps the legacy path (the chat pipeline reads the live
    # index only).
    assert item_executor_name(chat, f"eval-{uuid4().hex}-t0") == EXECUTOR_LEGACY_RAG


@pytest.mark.parametrize("name", EXECUTOR_NAMES)
def test_every_executor_conforms_to_the_protocol(name: str) -> None:
    executor = get_executor(name)
    assert isinstance(executor, QuestionExecutor)
    assert executor.name == name


def test_unknown_executor_is_refused() -> None:
    with pytest.raises(ValueError, match="Unknown evaluation executor"):
        get_executor("nope")


def test_item_settings_cold_warm_and_trial_seed() -> None:
    cold = settings_for_item(_ctx(), trial=0)
    assert cold == ExecutionSettings(
        temperature=0.0, seed=settings.evaluation_seed, bypass_caches=True, trial=0
    )
    third = settings_for_item(_ctx(run_config=SimpleNamespace(cache_mode="warm")), trial=2)
    assert third.seed == settings.evaluation_seed + 2
    assert third.bypass_caches is False and third.trial == 2


# --- execute wrapper -----------------------------------------------------------------------


class _Probe(ExecutorBase):
    name = "probe"

    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.seen: list[tuple[GenerationDeterminism | None, bool]] = []

    async def compute(self, ctx: Any, question: Any, target: Any) -> Any:
        self.seen.append((active_determinism(), namespace_bypassed("query_embedding")))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _computation(details: dict[str, Any] | None = None) -> Any:
    metrics = SimpleNamespace(
        token_input_count=10,
        token_output_count=4,
        token_cached_count=2,
        llm_call_count=3,
        cost_usd=0.5,
    )
    return SimpleNamespace(
        generated_answer="answer",
        latency_ms=42,
        metrics=metrics,
        details=details if details is not None else {},
    )


@pytest.mark.asyncio
async def test_execute_runs_compute_inside_the_scope_and_types_the_result() -> None:
    details = {
        "citations": [{"chunk_id": "c"}],
        "retrieved_chunks": [{"chunk_id": "r"}],
        "selected_chunks": [{"chunk_id": "s"}],
        "latencies_ms": {"total": 9},
    }
    probe = _Probe(_computation(details))
    result = await probe.execute(
        _ctx(), QuestionSnapshot(id=uuid4(), question="q"), ExecutionTarget(),
        ExecutionSettings(seed=99, trial=1),
    )  # fmt: skip
    assert probe.seen == [(GenerationDeterminism(0.0, 99), True)]
    assert active_determinism() is None and namespace_bypassed("query_embedding") is False
    assert result.ok and result.executor == "probe" and result.trial == 1
    assert result.answer == "answer" and result.citations == [{"chunk_id": "c"}]
    assert result.retrieved_chunks == [{"chunk_id": "r"}]
    assert result.selected_chunks == [{"chunk_id": "s"}]
    assert result.timings_ms == {"total": 9}
    assert result.tokens.input_tokens == 10 and result.tokens.cached_tokens == 2
    assert result.tokens.llm_calls == 3 and result.tokens.cost_usd == Decimal("0.5")
    assert details["executor"] == "probe"
    assert details["execution"] == {
        "trial": 1,
        "temperature": 0.0,
        "seed": 99,
        "caches_bypassed": True,
    }


@pytest.mark.asyncio
async def test_a_warm_item_leaves_the_caches_on_and_missing_details_default() -> None:
    probe = _Probe(_computation())
    result = await probe.execute(
        _ctx(), QuestionSnapshot(id=uuid4(), question="q"), ExecutionTarget(),
        ExecutionSettings(bypass_caches=False),
    )  # fmt: skip
    assert probe.seen[0][1] is False
    assert result.timings_ms == {"total": 42}
    assert result.citations == [] and result.retrieved_chunks == []


@pytest.mark.asyncio
async def test_execute_returns_a_typed_error_not_an_exception() -> None:
    probe = _Probe(ProviderTimeoutError("secret provider detail"))
    result = await probe.execute(
        _ctx(), QuestionSnapshot(id=uuid4(), question="q"), ExecutionTarget(), ExecutionSettings()
    )
    assert not result.ok and result.computation is None
    assert result.error is not None and result.error.transient is True
    assert result.error.code == "provider_timeout"
    assert "secret" not in repr(result)


@pytest.mark.asyncio
async def test_the_base_class_has_no_compute() -> None:
    with pytest.raises(NotImplementedError):
        await ExecutorBase().compute(
            _ctx(), QuestionSnapshot(id=uuid4(), question="q"), ExecutionTarget()
        )


def test_execution_scope_and_ledger_defaults() -> None:
    with execution_scope(ExecutionSettings(seed=1, bypass_caches=False)):
        assert current_seed() == 1 and namespace_bypassed("query_embedding") is False
    bare = SimpleNamespace(
        metrics=SimpleNamespace(token_input_count=None, token_output_count=None, cost_usd=None)
    )
    ledger = ledger_of(bare)  # type: ignore[arg-type]
    assert (ledger.input_tokens, ledger.cached_tokens, ledger.llm_calls) == (0, 0, 0)
    assert ledger.cost_usd == Decimal(0)


def test_snapshot_copies_what_the_run_measures() -> None:
    question = SimpleNamespace(
        id=uuid4(),
        question="q",
        expected_answer="a",
        expected_document_id=uuid4(),
        expected_page_number=2,
        metadata_json={"k": 1},
    )
    snapshot = snapshot_of(question)  # type: ignore[arg-type]
    assert snapshot.question == "q" and snapshot.metadata_json == {"k": 1}
    assert snapshot.metadata_json is not question.metadata_json
    assert snapshot_of(replace_metadata(question)).metadata_json is None  # type: ignore[arg-type]
    assert ExecutionResult(executor="x").ok is False


def replace_metadata(question: Any) -> Any:
    return SimpleNamespace(**{**question.__dict__, "metadata_json": None})


def test_agent_score_is_read_defensively_from_stored_details() -> None:
    from app.workers.evaluation.engine.agent_summary import score_of

    assert score_of(None) is None
    assert score_of({"agent_score": "x"}) is None
    assert score_of({"agent_score": {"unknown_field": 1}}) is None


def test_fingerprint_integers_come_from_numbers_or_digit_strings_only() -> None:
    from app.workers.evaluation.engine.identity import _int_or_none

    assert _int_or_none(True) is None
    assert _int_or_none(0) is None
    assert _int_or_none(3) == 3
    assert _int_or_none(" 4 ") == 4
    assert _int_or_none("v1") is None
    assert _int_or_none(None) is None


# --- review follow-up ----------------------------------------------------------------------


def _pipeline_failure(code: str, status: int, inner: BaseException | None) -> RuntimeError:
    refusal = ChatPipelineError(code=code, status_code=status, message="m")
    refusal.__cause__ = inner
    wrapper = RuntimeError(code)
    wrapper.__cause__ = refusal
    return wrapper


def test_chat_pipeline_classifies_the_underlying_provider_error_first() -> None:
    from app.domains.ai.providers.errors import ProviderPolicyBlockedError

    executor = ChatPipelineExecutor()
    blocked = executor.classify(
        _pipeline_failure("generation_failed", 503, ProviderPolicyBlockedError("x"))
    )
    assert (blocked.code, blocked.transient) == ("provider_blocked", False)
    timeout = executor.classify(
        _pipeline_failure("generation_failed", 503, ProviderTimeoutError("t"))
    )
    assert timeout.transient is True
    # An unknown cause (a bug in retrieval) falls back to the status code.
    unknown = executor.classify(_pipeline_failure("retrieval_failed", 503, ValueError("bug")))
    assert (unknown.code, unknown.transient) == ("retrieval_failed", True)
    no_cause = executor.classify(_pipeline_failure("document_not_found", 404, None))
    assert (no_cause.code, no_cause.transient) == ("document_not_found", False)


def test_classify_stops_on_a_cause_cycle_and_a_long_chain() -> None:
    first, second = RuntimeError("a"), RuntimeError("b")
    first.__cause__, second.__cause__ = second, first
    assert classify_error(first).code == "item_failed"
    chain: BaseException = ProviderTimeoutError("t")
    for _ in range(10):
        link = RuntimeError("wrap")
        link.__cause__ = chain
        chain = link
    # The known error sits deeper than the cap: not followed.
    assert classify_error(chain).code == "item_failed"
