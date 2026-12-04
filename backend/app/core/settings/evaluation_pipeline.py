"""Evaluation through the chat pipeline (1.2.0, R12-11).

- ``EVALUATION_PIPELINE_DEFAULT``: the pipeline an evaluation run uses when its config does
  not name one. ``legacy`` (the default, the earlier behaviour) is the evaluation worker's
  own retrieve, rerank, and generate path; ``chat`` runs every question through
  ``ChatPipeline`` in the evaluation transport, so rewrite, packing, repair, the verifier,
  and the caches are evaluated as users experience them, and the run reports tokens, calls,
  repair rate, and cost per question from the token ledger.
- ``EVALUATION_SETTING_OVERRIDES_ENABLED``: whether an evaluation run may override the
  allow-listed rollout settings of this release for its own duration (the A/B variants of
  F304 compare a default change before it ships). The worker applies the overrides to its
  own process only and holds a process lock while they are applied.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

EvaluationPipelineName = Literal["legacy", "chat"]


class EvaluationPipelineSettings(BaseModel):
    evaluation_pipeline_default: EvaluationPipelineName = "legacy"
    evaluation_setting_overrides_enabled: bool = True
