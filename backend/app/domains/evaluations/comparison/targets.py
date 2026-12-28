"""Which target of a reference run is the same as a target of the compared run.

Targets are matched by the hash of their chunking configuration, then by their label. Two
runs with one target each always pair: that is how a configuration change is compared.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

_CONFIG_KEYS = (
    "chunking_profile_id",
    "chunking_profile_config",
    "chunking_strategy",
    "profile_version",
)


def _targets(config: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    stored = config.get("comparison_targets")
    if isinstance(stored, list) and stored:
        return [target if isinstance(target, Mapping) else {} for target in stored]
    return [{**{key: config.get(key) for key in _CONFIG_KEYS}, "label": config.get("run_name")}]


def _digest(target: Mapping[str, Any]) -> str:
    fields = {key: target.get(key) for key in _CONFIG_KEYS}
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).hexdigest()


def matching_target(
    candidate: Mapping[str, Any], reference: Mapping[str, Any], index: int
) -> int | None:
    """The reference's target index for the candidate's target ``index``, else ``None``."""
    mine, theirs = _targets(candidate), _targets(reference)
    if index >= len(mine):
        return None
    if len(mine) == 1 and len(theirs) == 1:
        return 0
    target = mine[index]
    label = target.get("label")
    same = [i for i, other in enumerate(theirs) if _digest(other) == _digest(target)]
    if same:
        return next((i for i in same if theirs[i].get("label") == label), same[0])
    labelled = [i for i, other in enumerate(theirs) if label and other.get("label") == label]
    return labelled[0] if len(labelled) == 1 else None
