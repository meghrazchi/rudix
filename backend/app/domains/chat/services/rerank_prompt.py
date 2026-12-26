"""Labels, output budget, and output cap check of the listwise reranker's prompt.

The listwise model answers one JSON score per candidate, named by the candidate's key. Keys
are chunk UUIDs (about 20 tokens each), while the output cap has always been eight tokens per
candidate, so a batch of five or more cannot be answered completely within it. A provider that
enforces ``max_tokens`` cuts the JSON, which is rejected: the calls are paid for and the vector
order is kept. A server that ignores the cap returns usable scores.

- ``output_cannot_fit`` finds such a batch before it is sent
  (``RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED``, off by default).
- ``RERANK_COMPACT_PROMPT_ENABLED`` labels the candidates ``c1``, ``c2``, ... and asks for
  a budget their scores fit in, so the batch is really scored.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

_MIN_OUTPUT_TOKENS = 64
_LEGACY_TOKENS_PER_SCORE = 8
# ``{"key": "c12", "score": 0.87}, `` is about 14 tokens.
_COMPACT_TOKENS_PER_SCORE = 20
# Generous on purpose: UUIDs and JSON punctuation take one token per two to three
# characters, so only a batch certainly beyond the cap is skipped.
_MAX_CHARS_PER_TOKEN = 4


@dataclass(frozen=True)
class BatchLabels:
    """The label of each candidate key in the prompt, and the output cap of the batch."""

    by_key: dict[str, str]
    max_tokens: int
    compact: bool = False

    def key_for(self, label: str) -> str:
        """The candidate key of a label the model returned (unknown labels stay as is)."""
        if not self.compact:
            return label
        return {value: key for key, value in self.by_key.items()}.get(label.strip(), label)


def batch_labels(keys: Sequence[str], *, compact: bool) -> BatchLabels:
    if compact:
        return BatchLabels(
            by_key={key: f"c{index}" for index, key in enumerate(keys, start=1)},
            max_tokens=_MIN_OUTPUT_TOKENS + len(keys) * _COMPACT_TOKENS_PER_SCORE,
            compact=True,
        )
    return BatchLabels(
        by_key={key: key for key in keys},
        max_tokens=max(_MIN_OUTPUT_TOKENS, len(keys) * _LEGACY_TOKENS_PER_SCORE),
    )


def output_cannot_fit(labels: BatchLabels) -> bool:
    """Whether the shortest valid answer for the batch is longer than its output cap."""
    shortest = json.dumps(
        {"scores": [{"key": label, "score": 0} for label in labels.by_key.values()]},
        separators=(",", ":"),
    )
    return len(shortest) / _MAX_CHARS_PER_TOKEN > labels.max_tokens
