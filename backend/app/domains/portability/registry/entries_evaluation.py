"""Portability registry entries: tenant data, evaluation (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    TableEntry,
    child,
    tenant,
)

EVALUATION: tuple[TableEntry, ...] = (
    child("ab_experiment_runs", (("experiment_id", "ab_experiments"),), users=("triggered_by_id",)),
    child(
        "ab_experiment_variant_runs",
        (("experiment_run_id", "ab_experiment_runs"), ("experiment_id", "ab_experiments")),
    ),
    child(
        "ab_experiment_variants",
        (("experiment_id", "ab_experiments"),),
        users=("approved_by_id",),
    ),
    tenant("ab_experiments", users=("created_by_id",)),
    child(
        "evaluation_dataset_versions",
        (("evaluation_set_id", "evaluation_sets"),),
        users=("published_by_id",),
    ),
    child("evaluation_questions", (("evaluation_set_id", "evaluation_sets"),), users=("owner_id",)),
    child(
        "evaluation_results",
        (("evaluation_run_id", "evaluation_runs"), ("evaluation_set_id", "evaluation_sets")),
    ),
    child("evaluation_runs", (("evaluation_set_id", "evaluation_sets"),)),
    tenant("evaluation_sets", users=("owner_id",)),
    child(
        "prompt_template_versions",
        (("prompt_template_id", "prompt_templates"),),
        users=("created_by_id", "published_by_id", "reviewed_by_id"),
    ),
    tenant("prompt_templates", users=("created_by_id", "updated_by_id")),
    child(
        "quality_gate_runs",
        (("quality_gate_id", "quality_gates"),),
        users=("overridden_by_id", "triggered_by_id"),
    ),
    tenant("quality_gates", users=("created_by_id",)),
    tenant("rag_profile_collection_overrides", users=("created_by_id",)),
    child("rag_profile_versions", (("rag_profile_id", "rag_profiles"),), users=("changed_by_id",)),
    tenant("rag_profiles", users=("created_by_id", "updated_by_id")),
    tenant("safety_eval_cases"),
    child("safety_eval_results", (("safety_eval_run_id", "safety_eval_runs"),)),
    tenant("safety_eval_runs"),
)
