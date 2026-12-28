"""Per-run setting overrides of an evaluation through the chat pipeline (1.2.0, R12-11).

Every default change of this release ships as an A/B variant first (F304): a variant's
evaluation run names the rollout settings it changes in ``config.setting_overrides``. Only
the settings below can be overridden; each value is validated with the setting's own type
and bounds, then the overridden settings go through the same cross-field checks the
settings run at startup (an ``api`` reranker needs ``RERANK_API_URL``, for example), so an
inconsistent combination is rejected up front with a 422 instead of failing mid-run. Secrets, URLs, model names, credentials, isolation and security switches are
never on the list.

The evaluation worker applies the overrides to its own process for the duration of the run
(``apply_setting_overrides``), under a process lock, and restores the previous values
afterwards, whatever the outcome. The evaluation queue's worker runs one task per process
(the default ``prefork`` pool), so no chat request and no other organisation's run ever sees
an override. A ``threads`` eval pool with ``WORKER_POOL_EVAL_CONCURRENCY`` above 1 would
share the process settings between concurrent runs, so overrides are rejected there.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Annotated, Any, Final

from pydantic import TypeAdapter, ValidationError

from app.core.config import Settings, settings
from app.core.settings.rag import validate_rag_thresholds
from app.core.settings.rerank import validate_rerank_adapters
from app.core.token_profile import pin_settings

SettingValue = bool | int | float | str

OVERRIDABLE_SETTINGS: Final[frozenset[str]] = frozenset(
    {
        # R12-03: the reranker adapter.
        "rerank_default_adapter",
        # R12-04: prompt layout for provider caching.
        "prompt_cache_layout_enabled",
        # R12-05: leaner prompt and output.
        "chat_lean_prompt_enabled",
        "chat_answer_max_output_tokens",
        "chat_context_token_counter",
        # Source markers in the answer prompt.
        "chat_sentence_sources_enabled",
        # R12-06: repair instead of regeneration.
        "chat_answer_repair_enabled",
        "chat_answer_repair_model_enabled",
        "chat_answer_structured_output_enabled",
        # R12-07: adaptive pipeline depth.
        "chat_adaptive_rewrite_enabled",
        "chat_adaptive_verifier_enabled",
        "chat_adaptive_verifier_confidence_threshold",
        "chat_adaptive_verifier_sample_rate",
        "chat_adaptive_conflict_enabled",
        # R12-08: semantic answer cache and the verified-answer shortcut.
        "chat_semantic_answer_cache_enabled",
        "chat_semantic_answer_cache_threshold",
        "chat_verified_answer_shortcut_enabled",
        # R12-09: follow-up questions.
        "chat_history_mode",
        # R12-10: retrieval quality defaults.
        "chat_query_filters_enabled",
        "chat_near_duplicate_collapse_enabled",
        "chat_code_search_enabled",
        # Token efficiency: a whole profile, or one of its settings.
        "token_profile",
        "rerank_compact_prompt_enabled",
        "rerank_skip_impossible_output_enabled",
        "rerank_default_candidate_chars",
        "chat_parent_context_dedupe_enabled",
        "agent_lean_tool_results_enabled",
        "agent_history_keep_recent_results",
    }
)
MAX_SETTING_OVERRIDES: Final = 32
# The startup cross-field checks that read an overridable setting.
_CROSS_FIELD_CHECKS: Final[tuple[Callable[[Settings], None], ...]] = (
    validate_rerank_adapters,
    validate_rag_thresholds,
)


class SettingOverridesBusyError(RuntimeError):
    """Another evaluation run in this process holds the overrides."""


_lock = threading.Lock()


def _adapter(name: str) -> TypeAdapter[Any]:
    field = Settings.model_fields[name]
    annotated: Any = (
        Annotated[field.annotation, *field.metadata]  # type: ignore[name-defined]
        if field.metadata
        else field.annotation
    )
    return TypeAdapter(annotated)


def _check_consistency(overrides: Mapping[str, SettingValue]) -> None:
    candidate = settings.model_copy(update=dict(overrides))
    for check in _CROSS_FIELD_CHECKS:
        try:
            check(candidate)
        except ValueError as exc:
            raise ValueError(
                "setting_overrides: the values are inconsistent with this deployment's settings"
            ) from exc


def validate_setting_overrides(raw: Mapping[str, object] | None) -> dict[str, SettingValue]:
    """The validated overrides; ``ValueError`` with a safe message on any invalid entry."""
    if not raw:
        return {}
    if not settings.evaluation_setting_overrides_enabled:
        raise ValueError("setting_overrides are disabled on this deployment")
    if settings.worker_pool_eval_pool == "threads" and settings.worker_pool_eval_concurrency > 1:
        raise ValueError(
            "setting_overrides need an evaluation worker that runs one task per process"
        )
    if len(raw) > MAX_SETTING_OVERRIDES:
        raise ValueError(f"setting_overrides accepts at most {MAX_SETTING_OVERRIDES} entries")
    validated: dict[str, SettingValue] = {}
    for name, value in raw.items():
        key = str(name).strip().lower()
        if key not in OVERRIDABLE_SETTINGS:
            raise ValueError(f"setting_overrides: {key[:64]} cannot be overridden")
        try:
            validated[key] = _adapter(key).validate_python(value)
        except ValidationError as exc:
            raise ValueError(f"setting_overrides: invalid value for {key}") from exc
    _check_consistency(validated)
    return validated


@contextmanager
def apply_setting_overrides(overrides: Mapping[str, object]) -> Iterator[None]:
    """Apply validated overrides to the process settings inside the block.

    ``SettingOverridesBusyError`` when another run of this process holds them."""
    if not overrides:
        yield
        return
    if not _lock.acquire(blocking=False):
        raise SettingOverridesBusyError("evaluation setting overrides are in use")
    previous = {name: getattr(settings, name) for name in overrides}
    try:
        for name, value in overrides.items():
            setattr(settings, name, value)
        # An override wins over the token profile and the organization's choice of one.
        with pin_settings(overrides):
            yield
    finally:
        for name, value in previous.items():
            setattr(settings, name, value)
        _lock.release()
