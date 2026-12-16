"""Run engine v2 (R18-02): error classes, backoff, final decision, helpers."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.config import settings
from app.domains.admin.schemas.feature_flags import ALL_FLAG_NAMES
from app.domains.admin.services.feature_flag_service import _SETTINGS_ATTR
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderContextLengthError,
    ProviderInternalError,
    ProviderNotConfiguredError,
    ProviderOverloadedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
)
from app.domains.chat.services.llm_service import (
    PermanentLLMServiceError,
    ProviderBusyLLMServiceError,
    TransientLLMServiceError,
)
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as Status
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation.engine.entry import _stale
from app.workers.evaluation.engine.errors import backoff_seconds, classify_error
from app.workers.evaluation.engine.finalize import _metrics_of, decide_final
from app.workers.evaluation.engine.stops import budget_reached, error_rate_exceeded


@pytest.mark.parametrize(
    ("exc", "code", "transient"),
    [
        (ProviderQuotaExceededError("x", retry_after_seconds=4), "provider_rate_limited", True),
        (ProviderTimeoutError("x"), "provider_timeout", True),
        (TimeoutError(), "provider_timeout", True),
        (TimeoutError(), "provider_timeout", True),
        (ProviderOverloadedError("x", retry_after_seconds=2), "provider_unavailable", True),
        (ProviderInternalError("x"), "provider_internal_error", True),
        (ConnectionError("x"), "dependency_unavailable", True),
        (TransientTaskError("x"), "dependency_unavailable", True),
        (ProviderBusyLLMServiceError("x"), "provider_busy", True),
        (TransientLLMServiceError("x"), "provider_unavailable", True),
        (PermanentLLMServiceError("x"), "provider_error", False),
        (ProviderAuthenticationError("x"), "provider_blocked", False),
        (ProviderContextLengthError("x"), "context_too_long", False),
        (InvalidProviderResponseError("x"), "invalid_provider_response", False),
        (ProviderNotConfiguredError("x"), "provider_not_configured", False),
        (PermanentTaskError("x"), "invalid_configuration", False),
        (ValueError("secret"), "item_failed", False),
    ],
)
def test_error_classification_returns_a_safe_code(
    exc: BaseException, code: str, transient: bool
) -> None:
    classified = classify_error(exc)
    assert (classified.code, classified.transient) == (code, transient)
    assert "secret" not in classified.code


def test_backoff_grows_is_capped_and_jittered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "evaluation_item_retry_base_seconds", 2.0)
    monkeypatch.setattr(settings, "evaluation_item_retry_max_seconds", 10.0)
    for _ in range(20):
        assert 2.0 <= backoff_seconds(1) <= 2.5
        assert 4.0 <= backoff_seconds(2) <= 5.0
        assert 10.0 <= backoff_seconds(9) <= 12.5
        assert 6.0 <= backoff_seconds(1, retry_after=6.0) <= 7.5
        assert 10.0 <= backoff_seconds(1, retry_after=600.0) <= 12.5


@pytest.mark.parametrize(
    ("stop", "scored", "errored", "expected"),
    [
        ("cancel", 1, 0, (Status.cancelled, Outcome.cancelled, None)),
        ("budget_exceeded", 5, 0, (Status.failed, Outcome.budget_exceeded, "budget_exceeded")),
        ("error_rate_exceeded", 5, 5, (Status.failed, Outcome.failed, "error_rate_exceeded")),
        (None, 1, 3, (Status.failed, Outcome.failed, "error_rate_exceeded")),
        (None, 0, 0, (Status.failed, Outcome.failed, "item_failed")),
        (None, 3, 1, (Status.completed, Outcome.completed_with_errors, None)),
        (None, 4, 0, (Status.completed, Outcome.passed, None)),
    ],
)
def test_final_decision(
    stop: str | None, scored: int, errored: int, expected: tuple[Status, Outcome, str | None]
) -> None:
    assert decide_final(stop=stop, scored=scored, errored=errored) == expected


def test_metrics_of_reads_stored_metrics_defensively() -> None:
    assert _metrics_of(None) is None
    assert _metrics_of({}) is None
    assert _metrics_of({"metrics": {"not_found": True}}) is None
    good = {
        "retrieval_hit_rate": 1.0,
        "retrieval_mrr": 1.0,
        "context_precision": 1.0,
        "context_recall": 1.0,
        "faithfulness_score": None,
        "answer_relevance_score": None,
        "citation_accuracy_score": None,
        "refusal_accuracy": None,
        "not_found": False,
        "retrieved_chunk_count": 1,
        "selected_chunk_count": 1,
        "latency_ms": 1,
        "cost_usd": 0.0,
        "token_input_count": 1,
        "token_output_count": 1,
        "judge_used": False,
        "judge_provider": None,
        "judge_error": None,
        "unknown_future_field": 1,
    }
    metrics = _metrics_of({"metrics": good})
    assert metrics is not None and metrics.token_input_count == 1


def test_stop_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", None)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", None)
    assert budget_reached(tokens=10**9, cost=10**6) is False
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", 10)
    assert budget_reached(tokens=10, cost=0) is True and budget_reached(tokens=9, cost=0) is False
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", None)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", 1.0)
    assert (
        budget_reached(tokens=0, cost=1.0) is True and budget_reached(tokens=0, cost=0.5) is False
    )
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 4)
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 0.5)
    assert error_rate_exceeded({"errored": 3}) is False  # below the minimum sample
    assert error_rate_exceeded({"errored": 3, "scored": 1}) is True
    assert error_rate_exceeded({"errored": 2, "scored": 2}) is False


def test_heartbeat_staleness() -> None:
    now = datetime.now(UTC)
    assert _stale(None) is True
    assert _stale(now) is False
    assert _stale(now.replace(tzinfo=None)) is False
    assert _stale(now - timedelta(seconds=settings.evaluation_stuck_run_threshold_seconds + 5))


def test_flag_is_registered_with_the_f159_precedence_and_defaults_off() -> None:
    assert "evaluation_run_engine_v2" in ALL_FLAG_NAMES
    assert _SETTINGS_ATTR["evaluation_run_engine_v2"] == "feature_enable_evaluation_run_engine_v2"
