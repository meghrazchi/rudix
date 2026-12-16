"""Which evaluation runs a quality gate may evaluate (1.8.0, R18-04).

A gate reads the ``test`` split of a published dataset version. A run on a draft dataset
(``allow_draft``) or on the ``dev`` split (or on ``all``, which includes it) is for tuning
and cannot be used by a gate. Runs recorded before R18-04 carry no marker and are accepted.
"""

from __future__ import annotations

from typing import Any

REFUSAL_DRAFT = "Evaluation run used a draft dataset; publish the dataset and run again"
REFUSAL_SPLIT = "Evaluation run did not use the test split; gates read the test split only"


def gate_refusal_reason(run_config: dict[str, Any]) -> str | None:
    """A safe message when the run cannot be used by a gate, else None."""
    if run_config.get("dataset_draft") is True:
        return REFUSAL_DRAFT
    if run_config.get("dataset_split") in ("dev", "all"):
        return REFUSAL_SPLIT
    return None
