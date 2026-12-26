"""Portability registry entries: tenant data, evaluation (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    Policy,
    TableEntry,
    child,
    drop,
    json_refs,
    target_org,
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
        rules={
            # 1.8.0 (R18-04): the snapshot holds the questions of the version, with their
            # ids and the documents they expect; all of them follow the id remap.
            "snapshot": json_refs(
                ("$.questions[*].id", "evaluation_questions"),
                ("$.questions[*].expected_document_id", "documents"),
                ("$.questions[*].expected_sources[*].document_id", "documents"),
                (
                    "$.questions[*].expected_sources[*].document_version_id",
                    "document_versions",
                ),
                ("$.questions[*].expected_sources[*].chunk_id", "document_chunks"),
            ),
        },
    ),
    child(
        "evaluation_questions",
        (("evaluation_set_id", "evaluation_sets"),),
        users=("owner_id",),
        rules={
            "expected_sources": json_refs(
                ("$[*].document_id", "documents"),
                ("$[*].document_version_id", "document_versions"),
                ("$[*].chunk_id", "document_chunks"),
            ),
        },
        note=(
            "1.8.0 (R18-04): expected_sources keeps the document, version and chunk ids "
            "of its references."
        ),
    ),
    child(
        "evaluation_results",
        (("evaluation_run_id", "evaluation_runs"), ("evaluation_set_id", "evaluation_sets")),
        rules={"organization_id": target_org()},
        note="1.8.0 (R18-01): organization_id is nullable until the contract migration.",
    ),
    tenant(
        "evaluation_calibration_examples",
        users=("created_by_id",),
        note="1.8.0 (R18-06): the labelled judge calibration set.",
    ),
    tenant(
        "evaluation_item_reviews",
        users=("reviewer_id",),
        note="1.8.0 (R18-06): human overrides of judge scores, beside the run items.",
    ),
    tenant(
        "evaluation_judge_cache",
        policy=Policy.SKIP,
        note="1.8.0 (R18-06): derived verdict cache, recomputed by the next judged run.",
    ),
    tenant(
        "evaluation_judge_calibrations",
        policy=Policy.SKIP,
        note="1.8.0 (R18-06): derived from the calibration set and a judge of this "
        "deployment; run the calibration again.",
    ),
    tenant(
        "evaluation_reference_runs",
        users=("pinned_by_id",),
        note="1.8.0 (R18-07): the pinned reference run of each dataset.",
    ),
    tenant(
        "evaluation_schedules",
        policy=Policy.SKIP,
        users=("owner_id",),
        note="1.8.0 (R18-11): a schedule starts work as its owner; create it again there.",
    ),
    tenant(
        "evaluation_run_items",
        note="1.8.0 (R18-01): one row per run, target, question and trial; no free text.",
    ),
    child(
        "evaluation_runs",
        (("evaluation_set_id", "evaluation_sets"),),
        rules={
            "organization_id": target_org(),
            "idempotency_key": drop("client idempotency key, meaningless in the new organization"),
        },
        note="1.8.0 (R18-01): fingerprint, counters and totals travel as recorded.",
    ),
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
