"""Reviewed JSON/JSONB columns that are exported as they are (R17-01).

A JSON column of an exported table must either carry a non-export rule or be listed here.
A new JSON column therefore fails ``tests/test_portability_registry.py`` until someone
classifies it. Columns that can hold secrets or environment-specific auth references
(sync cursors, provider config, tool arguments, free-form event metadata) are ruled ``drop``
in the entries instead and are absent from this list. Reviewed and kept on purpose:
``external_items.permissions`` and ``external_sources.permissions`` (source ACL snapshots,
principal names only, no credentials) and ``connector_sync_*`` cursors (history rows).
"""

from __future__ import annotations

REVIEWED_JSON_COLUMNS: dict[str, frozenset[str]] = {
    "ab_experiment_runs": frozenset(["comparison_report"]),
    "ab_experiment_variant_runs": frozenset(["metrics_summary"]),
    "ab_experiment_variants": frozenset(["config_snapshot"]),
    "ab_experiments": frozenset(["metrics_config"]),
    "automations": frozenset(["schedule"]),
    "agent_approvals": frozenset(["decision_payload", "request_payload"]),
    "agent_runs": frozenset(
        [
            "budget",
            "costs",
            "error_details",
            "observations",
            "outcome",
            "policy_snapshot",
            "request_snapshot",
            "usage_ledger",
        ]
    ),
    "agent_steps": frozenset(["error_details", "inputs", "metrics", "observation", "outputs"]),
    "agent_tool_calls": frozenset(["error", "output"]),
    "agent_tool_policy_overrides": frozenset(["required_roles"]),
    "ai_security_policies": frozenset(["agent_ids"]),
    "content_detectors": frozenset(["config"]),
    "content_findings": frozenset(["locations"]),
    "api_keys": frozenset(["scopes"]),
    "authorization_conflicts": frozenset(["context"]),
    "authorization_decision_logs": frozenset(["context", "trace"]),
    "bot_installations": frozenset(["default_source_scope"]),
    "chat_messages": frozenset(["trust_metadata_json"]),
    "collection_ai_response_policy_overrides": frozenset(["allowed_topics", "blocked_topics"]),
    "collections": frozenset(["rule_schema"]),
    "connector_permission_reviews": frozenset(["permission_snapshot", "scope_warnings"]),
    "connector_sync_conflicts": frozenset(["conflict_detail"]),
    "connector_sync_jobs": frozenset(["cursor", "schedule"]),
    "connector_sync_runs": frozenset(
        ["checkpoint_cursor", "cursor_after", "cursor_before", "error_details", "paging_state"]
    ),
    "document_chunks": frozenset(["source_regions", "table_metadata"]),
    "document_metadata": frozenset(["value_json"]),
    "document_processing_stages": frozenset(["metrics"]),
    "document_versions": frozenset(["chunking_profile_snapshot"]),
    "documents": frozenset(
        [
            "chunking_config_snapshot",
            "dlp_scan_result",
            "extraction_snapshot",
            "ocr_quality_snapshot",
            "reference_links",
            "security_scan_result",
        ]
    ),
    "evaluation_calibration_examples": frozenset(["context", "human_scores"]),
    "evaluation_questions": frozenset(["forbidden_content", "metadata", "required_facts"]),
    "evaluation_results": frozenset(["details"]),
    "evaluation_runs": frozenset(["config", "fingerprint", "summary"]),
    "evaluation_sets": frozenset(["scope"]),
    "external_item_tombstones": frozenset(["metadata"]),
    "external_items": frozenset(["metadata", "permissions"]),
    "external_sources": frozenset(["permissions"]),
    "incidents": frozenset(["affected_services"]),
    "message_feedback": frozenset(
        [
            "citations_json",
            "retrieval_diagnostics_json",
            "selected_citation_ids",
            "trust_metadata_json",
        ]
    ),
    "metadata_fields": frozenset(["allowed_values"]),
    "org_ai_response_policies": frozenset(["allowed_topics", "blocked_topics"]),
    "org_mcp_policies": frozenset(
        [
            "allowed_prompts",
            "allowed_resources",
            "allowed_roles",
            "allowed_tools",
            "capabilities_admin",
            "capabilities_member",
            "capabilities_owner",
            "capabilities_viewer",
        ]
    ),
    "org_model_profile_change_log": frozenset(["profile_snapshot"]),
    "org_model_profiles": frozenset(["cost_metadata"]),
    "org_model_provider_change_log": frozenset(["settings_snapshot"]),
    "org_model_provider_settings": frozenset(["disabled_models"]),
    "org_quota_change_log": frozenset(["policy_snapshot"]),
    "org_quota_policy": frozenset(["limits", "stage_limits"]),
    "org_sso_configs": frozenset(["attribute_mapping"]),
    "organization_chunking_profiles": frozenset(["config"]),
    "organization_governance_policies": frozenset(
        ["allowed_provider_profiles", "allowed_tool_names"]
    ),
    "pipeline_events": frozenset(["config", "error_details", "inputs", "logs", "outputs"]),
    "pipeline_runs": frozenset(["config", "error_details", "inputs", "logs", "outputs"]),
    "policy_evaluation_logs": frozenset(["violated_rules", "warning_flags"]),
    "prompt_template_versions": frozenset(["preview_context", "variable_schema", "variables"]),
    "quality_gate_runs": frozenset(["report"]),
    "quality_gates": frozenset(["thresholds"]),
    "query_knowledge_gaps": frozenset(["remediation_json"]),
    "rag_profile_versions": frozenset(["config_snapshot"]),
    "rag_profiles": frozenset(["config"]),
    "safety_eval_cases": frozenset(["metadata"]),
    "safety_eval_results": frozenset(["details"]),
    "safety_eval_runs": frozenset(["config", "summary"]),
    "service_accounts": frozenset(["scopes"]),
    "source_acl_mappings": frozenset(["metadata", "raw_acl"]),
    "source_references": frozenset(["locator", "metadata"]),
    "webhooks": frozenset(["event_types", "retry_policy"]),
}
