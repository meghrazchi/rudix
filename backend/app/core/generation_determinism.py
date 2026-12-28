"""Deterministic generation for one evaluation item (1.8.0, R18-03).

An evaluation item measures the system, not the sampling noise: inside the block every chat
completion request is built with temperature 0 and, where the provider supports one, a seed.
The switch is a context variable, so only the evaluation item (and the tasks it starts)
sees it; chat requests served by the same process are unaffected. Providers that do not
support a seed ignore it (``ProviderCapabilities.supports_seed``).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True)
class GenerationDeterminism:
    temperature: float = 0.0
    seed: int | None = None


_active: ContextVar[GenerationDeterminism | None] = ContextVar(
    "generation_determinism", default=None
)


@contextmanager
def deterministic_generation(
    *, temperature: float = 0.0, seed: int | None = None
) -> Iterator[GenerationDeterminism]:
    """Force ``temperature`` and ``seed`` on chat completion requests built inside the block."""
    value = GenerationDeterminism(temperature=temperature, seed=seed)
    token = _active.set(value)
    try:
        yield value
    finally:
        _active.reset(token)


def active_determinism() -> GenerationDeterminism | None:
    """The settings of the enclosing block, or ``None`` outside an evaluation item."""
    return _active.get()


def current_seed() -> int | None:
    """The seed a new request takes (``None`` outside an evaluation item)."""
    active = _active.get()
    return active.seed if active is not None else None
