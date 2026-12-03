"""Bypass of the chat result caches for one evaluation run (1.2.0, R12-11).

An evaluation run through the chat pipeline measures the pipeline itself, so by default
("cold") it neither reads nor writes the result caches: the query embedding, the rewrite,
the retrieval result, the reranker scores, and the exact and semantic answers. A "warm" run
leaves them on to measure hit rates. Configuration caches (principal, permission set,
feature flags, profiles, policies) are never bypassed: they hold no answer material.

The switch is a context variable, so only the evaluation run (and the tasks it starts)
sees it; chat requests served by the same process are unaffected. A bypassed namespace
behaves exactly like ``CACHE_ENABLED=false`` for that namespace: the loader runs and
nothing is stored.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Final

# The namespaces of the R05-05 and R12-03/R12-08 result caches (string literals: the core
# layer does not import the chat services that own them; a test keeps them in sync).
RESULT_CACHE_NAMESPACES: Final[frozenset[str]] = frozenset(
    {
        "query_embedding",
        "query_rewrite",
        "chat_retrieval",
        "rerank_score",
        "chat_answer",
        "chat_answer_semantic",
    }
)

_bypassed: ContextVar[frozenset[str]] = ContextVar("result_cache_bypass", default=frozenset())


@contextmanager
def bypass_result_caches(enabled: bool = True) -> Iterator[None]:
    """Bypass the result caches inside the block (a no-op when ``enabled`` is false)."""
    token = _bypassed.set(RESULT_CACHE_NAMESPACES if enabled else frozenset())
    try:
        yield
    finally:
        _bypassed.reset(token)


def namespace_bypassed(namespace: str) -> bool:
    """True when the current context bypasses ``namespace``."""
    return namespace in _bypassed.get()
