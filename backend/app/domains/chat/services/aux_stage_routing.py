"""Which model profile an auxiliary pipeline stage runs on (R12-02).

Every auxiliary stage defaults to the ``utility`` profile, which itself falls back to the
``chat`` profile until a cheaper helper model is configured. ``AUX_STAGE_TASK_TYPES`` pins
single stages, for example ``verifier=chat``. This module has no application imports so the
settings validator can use it.
"""

from __future__ import annotations

AUX_STAGES: frozenset[str] = frozenset(
    {"rewrite", "rerank", "conflict", "verifier", "refiner", "repair", "condense", "summary"}
)
_ALLOWED_TASK_TYPES: frozenset[str] = frozenset({"chat", "utility"})
DEFAULT_AUX_TASK_TYPE = "utility"


def parse_stage_task_types(raw: str) -> dict[str, str]:
    """Parse ``stage=task_type`` pairs (comma separated); raise ``ValueError`` on bad input."""
    mapping: dict[str, str] = {}
    for part in (raw or "").split(","):
        entry = part.strip()
        if not entry:
            continue
        stage, sep, task = (piece.strip().lower() for piece in entry.partition("="))
        if not sep or stage not in AUX_STAGES:
            raise ValueError(f"AUX_STAGE_TASK_TYPES: unknown stage in '{entry}'")
        if task not in _ALLOWED_TASK_TYPES:
            raise ValueError(f"AUX_STAGE_TASK_TYPES: task type must be chat or utility: '{entry}'")
        mapping[stage] = task
    return mapping


def task_type_for_stage(stage: str, overrides: str) -> str:
    """``chat`` or ``utility`` for one stage, honouring the override setting."""
    if stage not in AUX_STAGES:
        raise ValueError(f"unknown auxiliary stage: {stage}")
    return parse_stage_task_types(overrides).get(stage, DEFAULT_AUX_TASK_TYPE)


def profile_for_stage[P](
    stage: str, *, chat: P | None, utility: P | None, overrides: str
) -> P | None:
    """The profile an auxiliary stage runs on; ``None`` keeps the environment default."""
    if task_type_for_stage(stage, overrides) == "chat":
        return chat
    return utility if utility is not None else chat
