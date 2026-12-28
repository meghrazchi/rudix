"""Coverage round 2: Langfuse tracer sampling, re-init, init failure and trace tags."""

from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.core import langfuse_tracer as tracer
from app.core.config import settings
from tests.test_langfuse_f271 import _make_metadata, _reset_tracer


@pytest.fixture(autouse=True)
def _clean_tracer() -> Any:
    _reset_tracer()
    yield
    _reset_tracer()


def test_should_sample_uses_the_random_draw_for_fractional_rates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert tracer._should_sample(1.0) is True
    assert tracer._should_sample(0.0) is False
    monkeypatch.setattr(tracer.random, "random", lambda: 0.3)
    assert tracer._should_sample(0.5) is True
    monkeypatch.setattr(tracer.random, "random", lambda: 0.7)
    assert tracer._should_sample(0.5) is False


def test_repeated_init_returns_the_current_enabled_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "langfuse_enabled", False)
    assert tracer.init_langfuse(runtime="api") is False
    # The second call is served from the per-process cache and reports the client state.
    assert tracer.init_langfuse(runtime="api") is False
    tracer._langfuse_client = object()
    assert tracer.init_langfuse(runtime="api") is True


def test_init_failure_other_than_missing_package_disables_langfuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def exploding_client(**_kw: Any) -> Any:
        raise RuntimeError("bad credentials")

    monkeypatch.setattr(settings, "langfuse_enabled", True)
    monkeypatch.setattr(settings, "langfuse_public_key", "pk")
    monkeypatch.setattr(
        settings, "langfuse_secret_key", SimpleNamespace(get_secret_value=lambda: "sk")
    )
    monkeypatch.setattr(settings, "langfuse_base_url", "http://langfuse:3030")
    monkeypatch.setitem(sys.modules, "langfuse", SimpleNamespace(Langfuse=exploding_client))
    assert tracer.init_langfuse(runtime="worker") is False
    assert tracer._langfuse_client is None


def test_prometheus_failures_never_reach_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core import metrics

    monkeypatch.setattr(metrics.settings, "metrics_enabled", True)

    def boom(**_kw: Any) -> None:
        raise RuntimeError("registry broken")

    monkeypatch.setattr(metrics, "record_rag_query", boom)
    tracer.trace_chat_query(_make_metadata())  # must not raise (client disabled afterwards)


def test_trace_tags_include_fallback_and_trust_level(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    tracer._langfuse_client = client
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    tracer.trace_chat_query(
        _make_metadata(
            fallback_used=True,
            fallback_reason="provider_down",
            trust_level="high",
            not_found=True,
            citation_validation_failed=True,
            llm_provider="openai",
        )
    )
    tags = client.trace.call_args.kwargs["tags"]
    assert {"fallback_used", "not_found", "citation_validation_failed", "trust:high"} <= set(tags)
    assert "model:gpt-4o-mini" in tags and "provider:openai" in tags


def test_a_trace_without_a_provider_has_no_provider_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    client = MagicMock()
    tracer._langfuse_client = client
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    tracer.trace_chat_query(_make_metadata(llm_provider=None))
    tags = client.trace.call_args.kwargs["tags"]
    assert not [tag for tag in tags if tag.startswith("provider:")]
