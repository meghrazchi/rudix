"""The token profile: one name that selects values for the token switches.

Precedence of a profiled setting, highest first:

1. an evaluation override of that setting (``pin_settings``, one run of the eval worker);
2. the deployment's own explicit value (environment or ``.env``), whatever it is;
3. the active profile's value: an evaluation override of ``token_profile``, else the
   organization's choice, else ``TOKEN_PROFILE``;
4. the setting's default.

Code reads a profiled setting with ``token_setting(name)``. Outside ``token_profile_scope``
(or before the organization's choice is resolved) the deployment profile applies. The scope
is a context variable, so it follows the asyncio task and the tasks started inside it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final, cast, get_args

from app.core.config import settings
from app.core.settings.token_efficiency import TokenProfileName

SettingValue = bool | int | float | str

TOKEN_PROFILES: Final[tuple[str, ...]] = get_args(TokenProfileName)

# Left out on the offline numbers (TOKEN_EFFICIENCY_PLAN.md), each still its own switch: the
# prompt cache layout (its static prefix is below what providers cache), the near-duplicate
# collapse (freed slots are refilled), and the compact rerank prompt (adds a working call).
_BALANCED: Final[dict[str, SettingValue]] = {
    # 1.2.0 switches (docs/roadmap/V1_2_0_ROLLOUT.md).
    "chat_lean_prompt_enabled": True,
    "chat_answer_max_output_tokens": 4096,
    "chat_adaptive_rewrite_enabled": True,
    "chat_adaptive_verifier_enabled": True,
    "chat_adaptive_conflict_enabled": True,
    # docs/roadmap/TOKEN_EFFICIENCY_PLAN.md.
    "chat_parent_context_dedupe_enabled": True,
    "chat_aux_max_output_tokens": 4096,
    "agent_lean_tool_results_enabled": True,
    "graph_extraction_skip_unlinkable_chunks": True,
    "graph_extraction_cache_enabled": True,
}
_ECONOMY: Final[dict[str, SettingValue]] = {
    **_BALANCED,
    "chat_answer_max_output_tokens": 2048,
    "chat_aux_max_output_tokens": 2048,
    "rerank_default_candidate_chars": 800,
    "agent_history_keep_recent_results": 2,
    "graph_extraction_combined_enabled": True,
}
PROFILE_VALUES: Final[Mapping[str, Mapping[str, SettingValue]]] = MappingProxyType(
    {
        "standard": MappingProxyType({}),
        "balanced": MappingProxyType(_BALANCED),
        "economy": MappingProxyType(_ECONOMY),
    }
)
PROFILED_SETTINGS: Final[frozenset[str]] = frozenset(_BALANCED) | frozenset(_ECONOMY)
# Read once: a later assignment to ``settings`` (evaluation overrides) also marks a field as set.
_EXPLICIT: Final[frozenset[str]] = PROFILED_SETTINGS & frozenset(settings.model_fields_set)


@dataclass
class ActiveTokenProfile:
    """The organization's choice of the current unit of work; ``None`` inherits."""

    organization_profile: str | None = None


_ACTIVE: ContextVar[ActiveTokenProfile | None] = ContextVar("rudix_token_profile", default=None)
# Settings an evaluation run overrides (process-wide, under the overrides' process lock).
_pinned: frozenset[str] = frozenset()


def is_token_profile(value: object) -> bool:
    return isinstance(value, str) and value in PROFILE_VALUES


@contextmanager
def token_profile_scope(organization_profile: str | None = None) -> Iterator[ActiveTokenProfile]:
    """The unit of work of one organization; ``organization_profile`` may be set later on the
    yielded object, once the organization's settings are read."""
    active = ActiveTokenProfile(organization_profile)
    token = _ACTIVE.set(active)
    try:
        yield active
    finally:
        _ACTIVE.reset(token)


def set_organization_profile(value: str | None) -> None:
    """Record the organization's choice in the open scope (a no-op outside one)."""
    active = _ACTIVE.get()
    if active is not None:
        active.organization_profile = value


@contextmanager
def pin_settings(names: Iterable[str]) -> Iterator[None]:
    """Evaluation overrides of ``names`` win over the profile and the organization's choice."""
    global _pinned
    previous = _pinned
    _pinned = previous | frozenset(names)
    try:
        yield
    finally:
        _pinned = previous


def explicit_settings() -> frozenset[str]:
    """Profiled settings the deployment sets itself (environment or ``.env``)."""
    return _EXPLICIT


def active_profile() -> str:
    if "token_profile" not in _pinned:
        active = _ACTIVE.get()
        chosen = active.organization_profile if active is not None else None
        # A stored value this release does not know falls back to the deployment's.
        if chosen is not None and is_token_profile(chosen):
            return chosen
    return settings.token_profile


def token_setting(name: str) -> Any:
    """The effective value of a setting under the active profile (any other setting: its
    own value)."""
    values = PROFILE_VALUES[active_profile()]
    if name in values and name not in _pinned and name not in explicit_settings():
        return values[name]
    return getattr(settings, name)


def token_flag(name: str) -> bool:
    return bool(token_setting(name))


def token_int(name: str) -> int:
    return cast(int, token_setting(name))


def effective_token_settings() -> dict[str, SettingValue]:
    """Every profiled setting as it applies now (evaluation record, admin view)."""
    return {name: token_setting(name) for name in sorted(PROFILED_SETTINGS)}


def held_back_settings(profile: str) -> list[str]:
    """Settings ``profile`` would change but the deployment's explicit value keeps."""
    explicit = explicit_settings()
    return sorted(
        name
        for name, value in PROFILE_VALUES[profile].items()
        if name in explicit and getattr(settings, name) != value
    )
