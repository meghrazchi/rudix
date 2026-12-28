"""Who a model call is made for and what it is for (1.1.0, R11-10).

Callers name the task of the model calls they make (``llm_task("rerank")``); the provider
layer reads it when it traces each call (``trace_llm_call``). Without a task, chat calls are
traced as ``chat`` and embedding calls as ``embedding``.

``llm_usage_ledger()`` collects the credential source and cached input tokens of the calls
made inside it, so the usage row written for the unit of work can say which key paid for it
(``UsageEvent.credential_source``). Ledgers are open around a chat answer, an agent run and
each agent tool call, a vector reindex of one document, and each ingestion embed batch (the
batch part keeps the sources, so ``finalize`` can write them even in a later task).

The credential source of the call in flight (``organization`` or ``platform``) is set by the
routed providers around the delegated call (``credential_source_scope``).

Context variables follow the asyncio task, so a scope covers the calls awaited inside it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

MIXED_CREDENTIAL_SOURCE = "mixed"
PLATFORM_CREDENTIAL_SOURCE = "platform"


@dataclass(frozen=True)
class LLMCallScope:
    task_type: str | None = None
    user_id: str | None = None
    # The model profile's ``cost_metadata`` for the calls of this task (``pricing``).
    cost_metadata: Mapping[str, Any] | None = None
    # R14-04: the document the calls are made for (graph extraction), for per-document cost.
    document_id: str | None = None


@dataclass
class LLMUsageLedger:
    """Credential sources and cached input tokens of the calls made inside the ledger."""

    parent: LLMUsageLedger | None = None
    calls: int = 0
    cached_input_tokens: int = 0
    sources: set[str] = field(default_factory=set)
    # R12-01: the source of the most recent call, for the per-stage token ledger.
    last_source: str | None = None

    def record(self, credential_source: str, cached_input_tokens: int = 0) -> None:
        ledger: LLMUsageLedger | None = self
        while ledger is not None:
            ledger.calls += 1
            ledger.cached_input_tokens += max(0, cached_input_tokens)
            ledger.sources.add(credential_source)
            ledger.last_source = credential_source
            ledger = ledger.parent

    @property
    def credential_source(self) -> str | None:
        """The one source of every call, ``mixed`` when they differ, None without calls."""
        return combined_credential_source(self.sources)


def combined_credential_source(sources: Iterable[str]) -> str | None:
    """One source for several calls: the shared one, ``mixed`` when they differ, None for
    no calls."""
    distinct = set(sources)
    if not distinct:
        return None
    if len(distinct) > 1:
        return MIXED_CREDENTIAL_SOURCE
    return next(iter(distinct))


_EMPTY_SCOPE = LLMCallScope()
_SCOPE: ContextVar[LLMCallScope | None] = ContextVar("rudix_llm_call_scope", default=None)
_LEDGER: ContextVar[LLMUsageLedger | None] = ContextVar("rudix_llm_usage_ledger", default=None)
_CREDENTIAL_SOURCE: ContextVar[tuple[str, str | None] | None] = ContextVar(
    "rudix_llm_credential_source", default=None
)


@dataclass
class LLMCallCollector:
    """The traces of the model calls made inside (``trace_llm_call`` appends them), and what
    they are made for: an evaluation run and item (R18-08), so a unit of work can book its
    own usage and its traces can be linked to the run."""

    evaluation_run_id: str | None = None
    run_item_id: str | None = None
    calls: list[Any] = field(default_factory=list)


_COLLECTOR: ContextVar[LLMCallCollector | None] = ContextVar(
    "rudix_llm_call_collector", default=None
)


@contextmanager
def collect_llm_calls(
    *, evaluation_run_id: object | None = None, run_item_id: object | None = None
) -> Iterator[LLMCallCollector]:
    collector = LLMCallCollector(
        evaluation_run_id=str(evaluation_run_id) if evaluation_run_id is not None else None,
        run_item_id=str(run_item_id) if run_item_id is not None else None,
    )
    token = _COLLECTOR.set(collector)
    try:
        yield collector
    finally:
        _COLLECTOR.reset(token)


def current_call_collector() -> LLMCallCollector | None:
    return _COLLECTOR.get()


@contextmanager
def llm_task(
    task_type: str | None = None,
    *,
    user_id: object | None = None,
    cost_metadata: Mapping[str, Any] | None = None,
    document_id: object | None = None,
) -> Iterator[LLMCallScope]:
    """Name the task (and user, and document) of the model calls made inside. A new task
    does not inherit the outer task's ``cost_metadata``; the user and document are."""
    current = current_llm_scope()
    scope = LLMCallScope(
        task_type=task_type or current.task_type,
        user_id=str(user_id) if user_id is not None else current.user_id,
        cost_metadata=(
            cost_metadata
            if cost_metadata is not None or task_type is not None
            else current.cost_metadata
        ),
        document_id=str(document_id) if document_id is not None else current.document_id,
    )
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)


def current_llm_scope() -> LLMCallScope:
    return _SCOPE.get() or _EMPTY_SCOPE


@contextmanager
def llm_usage_ledger() -> Iterator[LLMUsageLedger]:
    """Collect the calls made inside; an outer ledger sees them too."""
    ledger = LLMUsageLedger(parent=_LEDGER.get())
    token = _LEDGER.set(ledger)
    try:
        yield ledger
    finally:
        _LEDGER.reset(token)


def current_usage_ledger() -> LLMUsageLedger | None:
    return _LEDGER.get()


@contextmanager
def credential_source_scope(source: str, organization_id: object | None = None) -> Iterator[None]:
    """The key (and organization) of the call delegated inside (routed providers)."""
    token = _CREDENTIAL_SOURCE.set((source, str(organization_id) if organization_id else None))
    try:
        yield
    finally:
        _CREDENTIAL_SOURCE.reset(token)


def current_credential_source() -> str:
    """The credential source of the call in flight (``platform`` when none was set)."""
    value = _CREDENTIAL_SOURCE.get()
    return value[0] if value is not None else PLATFORM_CREDENTIAL_SOURCE


def current_call_organization() -> str | None:
    """The organization a routed provider bound the call in flight to, if any."""
    value = _CREDENTIAL_SOURCE.get()
    return value[1] if value is not None else None
