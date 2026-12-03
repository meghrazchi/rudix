"""``trace_llm_call`` and its context (1.1.0, R11-10).

Covers the call context (task, user, cost metadata, usage ledger, credential source), the
trace builder (cost from the catalogue, safe error codes), the Prometheus counter without an
organization label, the platform Langfuse trace tagged with the organization, the
organization's own Langfuse project with the platform redaction and sampling as floor, and
that tracing never raises and never carries prompt text or keys.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import structlog
from pydantic import SecretStr

from app.core import langfuse_org_pool as pool_module
from app.core import langfuse_tracer, llm_call_tracing
from app.core.config import settings
from app.core.langfuse_org_pool import (
    OrgLangfuseConfig,
    OrgLangfusePool,
    effective_settings,
    org_langfuse_pool,
    stricter_redaction,
)
from app.core.llm_call_context import (
    LLMUsageLedger,
    credential_source_scope,
    current_call_organization,
    current_credential_source,
    current_llm_scope,
    current_usage_ledger,
    llm_task,
    llm_usage_ledger,
)
from app.core.llm_call_tracing import (
    LLM_CALLS_TOTAL,
    LLMCallTrace,
    build_llm_call_trace,
    error_code_for,
    trace_llm_call,
)
from app.core.settings.enums import LangfuseRedactionMode
from app.domains.ai.providers.errors import ProviderTimeoutError

ORG = str(uuid4())
SECRET = "sk-lf-" + "S3cr3tKey" * 3


def _config(version: str = "1", **overrides: Any) -> OrgLangfuseConfig:
    values: dict[str, Any] = {
        "host": "https://langfuse.example.com",
        "public_key": "pk-lf-public",
        "secret_key": SecretStr(SECRET),
        "redaction_mode": LangfuseRedactionMode.none,
        "sample_rate": 1.0,
        "capture_input_output": True,
        "version": version,
    }
    values.update(overrides)
    return OrgLangfuseConfig(**values)


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", False)
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", None)
    org_langfuse_pool.reset()
    yield
    org_langfuse_pool.reset()


def _count(**labels: str) -> float:
    return float(LLM_CALLS_TOTAL.labels(**labels)._value.get())


# --- call context ---------------------------------------------------------------------------


def test_task_scope_inherits_user_not_cost_metadata() -> None:
    assert current_llm_scope().task_type is None
    with llm_task(user_id="u1"):
        with llm_task("chat", cost_metadata={"a": 1}):
            assert current_llm_scope().cost_metadata == {"a": 1}
            with llm_task():
                assert current_llm_scope().cost_metadata == {"a": 1}
            with llm_task("rerank"):
                scope = current_llm_scope()
                assert (scope.task_type, scope.user_id, scope.cost_metadata) == (
                    "rerank",
                    "u1",
                    None,
                )
        assert current_llm_scope().task_type is None
    assert current_llm_scope().user_id is None


def test_usage_ledger_collects_sources_and_reports_mixed() -> None:
    assert current_usage_ledger() is None
    with llm_usage_ledger() as outer:
        assert outer.credential_source is None
        with llm_usage_ledger() as inner:
            inner.record("organization", 5)
        assert inner.credential_source == "organization"
        outer.record("platform", -3)
        assert (outer.calls, outer.cached_input_tokens) == (2, 5)
        assert outer.credential_source == "mixed"
    assert LLMUsageLedger().credential_source is None


def test_credential_source_scope() -> None:
    assert current_credential_source() == "platform"
    assert current_call_organization() is None
    with credential_source_scope("organization", ORG):
        assert current_credential_source() == "organization"
        assert current_call_organization() == ORG
    with credential_source_scope("platform"):
        assert current_call_organization() is None


# --- trace builder and counter --------------------------------------------------------------


def test_error_codes_are_class_names_only() -> None:
    assert error_code_for(ProviderTimeoutError("secret prompt text")) == "provider_timeout"
    assert error_code_for(KeyError("x")) == "key"
    assert error_code_for(type("Error", (Exception,), {})()) == "error"


def test_build_trace_takes_task_user_cost_and_request_id(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings, "model_price_catalog", json.dumps({"openai": {"m": {"input": 1, "output": 2}}})
    )
    structlog.contextvars.bind_contextvars(request_id="req-1")
    try:
        with llm_task("rerank", user_id="user-1"):
            trace = build_llm_call_trace(
                operation="chat",
                provider="openai",
                model="m",
                organization_id=ORG,
                input_tokens=1_000_000,
                output_tokens=-4,
                cached_input_tokens=-1,
                latency_ms=-3,
            )
    finally:
        structlog.contextvars.unbind_contextvars("request_id")
    assert trace.task_type == "rerank"
    assert trace.user_id == "user-1"
    assert trace.request_id == "req-1"
    assert trace.cost_usd == Decimal("1")
    assert (trace.output_tokens, trace.cached_input_tokens, trace.latency_ms) == (0, 0, 0)
    assert trace.credential_source == "platform"
    assert trace.outcome == "success"


def test_build_trace_defaults_and_error() -> None:
    trace = build_llm_call_trace(
        operation="embedding",
        provider="gemini",
        model="e",
        organization_id=None,
        error=ProviderTimeoutError("boom"),
        credential_source="organization",
    )
    assert trace.task_type == "embedding"
    assert trace.organization_id is None
    assert trace.cost_usd is None
    assert trace.error_code == "provider_timeout"
    assert trace.outcome == "error"
    assert trace.request_id is None


def _trace(**overrides: Any) -> LLMCallTrace:
    values: dict[str, Any] = {
        "operation": "chat",
        "provider": "openai",
        "model": "gpt-x",
        "task_type": "unit_task",
        "credential_source": "organization",
        "organization_id": ORG,
        "user_id": "user-1",
        "input_tokens": 10,
        "output_tokens": 5,
        "cached_input_tokens": 2,
        "cost_usd": Decimal("0.5"),
    }
    values.update(overrides)
    return LLMCallTrace(**values)


def test_trace_counts_without_org_label_and_feeds_the_ledger() -> None:
    labels = {
        "provider": "openai",
        "task_type": "unit_task",
        "credential_source": "organization",
        "outcome": "success",
    }
    before = _count(**labels)
    with llm_usage_ledger() as ledger:
        trace_llm_call(_trace())
    assert _count(**labels) == before + 1
    assert (ledger.calls, ledger.cached_input_tokens, ledger.credential_source) == (
        1,
        2,
        "organization",
    )
    assert "organization_id" not in LLM_CALLS_TOTAL._labelnames


def test_platform_langfuse_trace_is_tagged_and_metadata_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", client)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    trace_llm_call(_trace(error_code="provider_timeout", cost_usd=None))
    kwargs = client.trace.call_args.kwargs
    assert kwargs["name"] == "llm.unit_task"
    assert f"org:{ORG}" in kwargs["tags"]
    assert "credential_source:organization" in kwargs["tags"]
    assert "error" in kwargs["tags"]
    assert kwargs["user_id"] == langfuse_tracer.hash_user_id("user-1")
    assert kwargs["metadata"]["cost_usd"] is None
    generation = client.trace.return_value.generation.call_args.kwargs
    assert generation["level"] == "ERROR"
    assert generation["usage"]["total"] == 15
    assert "input" not in generation and "output" not in generation
    dumped = json.dumps(client.trace.call_args.kwargs, default=str)
    assert "user-1" not in dumped and SECRET not in dumped


def test_platform_trace_skipped_when_switched_off_or_unsampled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", client)
    monkeypatch.setattr(settings, "langfuse_trace_model_calls", False)
    trace_llm_call(_trace())
    monkeypatch.setattr(settings, "langfuse_trace_model_calls", True)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 0.0)
    trace_llm_call(_trace(organization_id=None, user_id=None))
    client.trace.assert_not_called()
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    trace_llm_call(_trace(organization_id=None, user_id=None, cost_usd=None))
    kwargs = client.trace.call_args.kwargs
    assert kwargs["user_id"] is None
    assert not any(tag.startswith("org:") for tag in kwargs["tags"])


async def test_trace_goes_to_the_org_project_only_for_that_org(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    org_client = MagicMock()
    pool = OrgLangfusePool(loader=_loader({ORG: _config()}), client_factory=lambda c: org_client)
    monkeypatch.setattr(pool_module, "org_langfuse_pool", pool)
    await pool.warm(ORG)
    trace_llm_call(_trace(organization_id=str(uuid4())))
    org_client.trace.assert_not_called()
    trace_llm_call(_trace())
    assert org_client.trace.call_count == 1


def test_trace_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_: LLMCallTrace) -> None:
        raise RuntimeError("emit failed")

    monkeypatch.setattr(llm_call_tracing, "_emit", boom)
    trace_llm_call(_trace())


# --- organization Langfuse pool -------------------------------------------------------------


def _loader(configs: dict[str, OrgLangfuseConfig | None], calls: list[str] | None = None) -> Any:
    async def load(organization_id: Any) -> OrgLangfuseConfig | None:
        if calls is not None:
            calls.append(str(organization_id))
        value = configs.get(str(organization_id))
        if isinstance(value, Exception):
            raise value
        return value

    return load


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_redaction_floor_and_effective_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    modes = LangfuseRedactionMode
    assert stricter_redaction(modes.inputs, modes.none) == modes.inputs
    assert stricter_redaction(modes.none, modes.all) == modes.all
    monkeypatch.setattr(settings, "langfuse_redaction_mode", modes.inputs)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 0.5)
    monkeypatch.setattr(settings, "langfuse_capture_input_output", False)
    redaction, rate, capture = effective_settings(_config(sample_rate=0.9))
    assert (redaction, rate, capture) == (modes.inputs, 0.5, False)
    monkeypatch.setattr(settings, "langfuse_capture_input_output", True)
    redaction, rate, capture = effective_settings(
        _config(redaction_mode=modes.all, sample_rate=0.1, capture_input_output=False)
    )
    assert (redaction, rate, capture) == (modes.all, 0.1, False)


async def test_pool_is_inert_while_disabled() -> None:
    calls: list[str] = []
    pool = OrgLangfusePool(loader=_loader({ORG: _config()}, calls))
    await pool.warm(ORG)
    await pool.warm(None)
    assert calls == []
    assert pool.get(ORG) is None


async def test_pool_loads_caches_reuses_and_replaces_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_settings_cache_seconds", 60)
    clock = Clock()
    calls: list[str] = []
    configs: dict[str, Any] = {ORG: _config("1")}
    built: list[MagicMock] = []

    def factory(config: OrgLangfuseConfig) -> MagicMock:
        client = MagicMock(name=f"client-{config.version}")
        built.append(client)
        return client

    pool = OrgLangfusePool(
        loader=_loader(configs, calls),
        client_factory=factory,
        clock=clock,
        retire=pool_module._shutdown,
    )
    await pool.warm(ORG)
    await pool.warm(ORG)
    assert len(calls) == 1
    first = pool.get(ORG)
    assert first is not None and first.client is built[0]
    clock.now += 61
    await pool.warm(ORG)  # same version: client kept
    assert pool.get(ORG).client is built[0]  # type: ignore[union-attr]
    configs[ORG] = _config("2")
    clock.now += 61
    await pool.warm(ORG)
    assert pool.get(ORG).client is built[1]  # type: ignore[union-attr]
    built[0].shutdown.assert_called_once()  # replaced: its threads are stopped
    built[1].shutdown.assert_not_called()
    configs[ORG] = None
    clock.now += 61
    await pool.warm(ORG)
    assert pool.get(ORG) is None
    built[1].shutdown.assert_called_once()
    await pool.warm("not-a-uuid")
    assert pool.get("not-a-uuid") is None
    assert pool.get(None) is None


async def test_pool_survives_loader_and_client_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_settings_cache_seconds", 60)
    clock = Clock()
    configs: dict[str, Any] = {ORG: RuntimeError("db down")}
    pool = OrgLangfusePool(
        loader=_loader(configs), client_factory=lambda c: MagicMock(), clock=clock
    )
    await pool.warm(ORG)
    assert pool.get(ORG) is None
    configs[ORG] = _config()
    clock.now += 61
    await pool.warm(ORG)
    kept = pool.get(ORG)
    assert kept is not None
    configs[ORG] = RuntimeError("db down again")
    clock.now += 61
    await pool.warm(ORG)
    assert pool.get(ORG) is kept

    def broken_factory(config: OrgLangfuseConfig) -> Any:
        raise RuntimeError("bad host")

    other = str(uuid4())
    failing = OrgLangfusePool(
        loader=_loader({other: _config()}), client_factory=broken_factory, clock=clock
    )
    await failing.warm(other)
    assert failing.get(other) is None


async def test_pool_evicts_least_recent_and_drops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_client_pool_size", 2)
    orgs = [str(uuid4()) for _ in range(3)]
    clients = {org: MagicMock() for org in orgs}
    pool = OrgLangfusePool(
        loader=_loader({org: _config(org) for org in orgs}),
        client_factory=lambda config: clients[config.version],
        retire=pool_module._shutdown,
    )
    for org in orgs:
        await pool.warm(org)
    assert pool.get(orgs[0]) is None
    clients[orgs[0]].shutdown.assert_called_once()  # evicted
    pool.drop(orgs[2])
    assert pool.get(orgs[2]) is None
    clients[orgs[2]].shutdown.assert_called_once()  # dropped
    pool.drop(orgs[2])
    pool.drop("not-a-uuid")
    clients[orgs[1]].shutdown.side_effect = RuntimeError("shutdown failed")
    pool.flush_all()  # process shutdown: every client stopped, failures swallowed
    clients[orgs[1]].shutdown.assert_called_once()
    assert pool.get(orgs[1]) is None
    assert clients[orgs[2]].shutdown.call_count == 1
    for client in clients.values():
        client.flush.assert_not_called()


async def test_pool_shuts_old_clients_down_in_a_background_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_client_pool_size", 1)
    done: dict[str, threading.Event] = {}
    callers: list[str] = []

    class Client:
        def __init__(self, name: str) -> None:
            self.name = name
            done[name] = threading.Event()

        def shutdown(self) -> None:
            callers.append(threading.current_thread().name)
            done[self.name].set()

    orgs = [str(uuid4()) for _ in range(3)]
    configs: dict[str, Any] = {org: _config(org) for org in orgs}
    pool = OrgLangfusePool(
        loader=_loader(configs), client_factory=lambda config: Client(config.version)
    )
    await pool.warm(orgs[0])
    await pool.warm(orgs[1])  # evicts orgs[0]
    pool.drop(orgs[1])
    await pool.warm(orgs[2])
    configs[orgs[2]] = _config("replaced")
    pool._entries[orgs[2]].loaded_at = -1e9  # expire the entry
    await pool.warm(orgs[2])  # new version: the old client is replaced
    for name in (orgs[0], orgs[1], orgs[2]):
        assert done[name].wait(timeout=5)
    assert not done["replaced"].is_set()
    assert callers == ["langfuse-org-shutdown"] * 3


async def test_pool_does_not_leak_real_langfuse_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Real SDK clients: evicted and dropped clients stop their consumer threads."""
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    monkeypatch.setattr(settings, "langfuse_org_client_pool_size", 1)
    orgs = [str(uuid4()) for _ in range(2)]
    pool = OrgLangfusePool(
        loader=_loader({org: _config(org, host="http://127.0.0.1:9") for org in orgs})
    )
    baseline = threading.active_count()
    await pool.warm(orgs[0])
    await pool.warm(orgs[1])  # evicts orgs[0]
    pool.drop(orgs[1])
    deadline = time.monotonic() + 15
    while threading.active_count() > baseline and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
    assert threading.active_count() <= baseline


# --- chat traces ----------------------------------------------------------------------------


def _chat_metadata() -> Any:
    return langfuse_tracer.ChatTraceMetadata(
        organization_id=ORG,
        user_id="user-1",
        session_id="s",
        message_id="m",
        question="the private question",
        answer="the private answer",
        scope_mode="all",
    )


async def test_chat_trace_tagged_and_org_copy_keeps_the_platform_floor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    platform = MagicMock()
    org_client = MagicMock()
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", platform)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    monkeypatch.setattr(settings, "langfuse_redaction_mode", LangfuseRedactionMode.inputs)
    monkeypatch.setattr(settings, "langfuse_org_projects_enabled", True)
    pool = OrgLangfusePool(
        loader=_loader({ORG: _config(redaction_mode=LangfuseRedactionMode.none)}),
        client_factory=lambda config: org_client,
    )
    monkeypatch.setattr(pool_module, "org_langfuse_pool", pool)
    await pool.warm(ORG)
    langfuse_tracer.trace_chat_query(_chat_metadata())
    assert f"org:{ORG}" in platform.trace.call_args.kwargs["tags"]
    org_trace = org_client.trace.call_args.kwargs
    # The organization asked for no redaction; the platform's "inputs" floor still applies.
    assert org_trace["input"] == "<redacted:question>"
    assert org_trace["output"] == "the private answer"
    assert langfuse_tracer.platform_client() is platform


def test_chat_trace_failure_is_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    platform = MagicMock()
    platform.trace.side_effect = RuntimeError("down")
    monkeypatch.setattr(langfuse_tracer, "_langfuse_client", platform)
    monkeypatch.setattr(settings, "langfuse_sample_rate", 1.0)
    langfuse_tracer.trace_chat_query(_chat_metadata())


def test_shutdown_stops_org_clients(monkeypatch: pytest.MonkeyPatch) -> None:
    flushed: list[bool] = []
    monkeypatch.setattr(org_langfuse_pool, "flush_all", lambda: flushed.append(True))
    langfuse_tracer.shutdown_langfuse()
    assert flushed == [True]
