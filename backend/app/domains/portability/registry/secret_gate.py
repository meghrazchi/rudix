"""Secret-looking column gate for the portability registry (R17-01).

A column whose name matches ``SECRET_COLUMN_PATTERN`` must be ruled drop/redact/reissue
unless the exact ``(table, column)`` pair was reviewed and sits in ``NON_SECRET_COLUMNS``.
"""

from __future__ import annotations

import re

SECRET_COLUMN_PATTERN = re.compile(
    r"hash|token|secret|password|passwd|(^|_)pass($|_)|credential|passphrase|encrypted|"
    r"fingerprint|cipher|signature|key|last4|hint|verification|recovery|salt|auth|cookie|"
    r"jwt|bearer|otp|private|(^|_)pin($|_)|cert"
)

# Reviewed per table: counters, content digests, key names (settings, not secrets), public
# certificates and auth-type labels.
NON_SECRET_COLUMNS: dict[str, frozenset[str]] = {
    "ab_experiment_variants": frozenset(["model_profile_key"]),
    "activity_timeline_events": frozenset(["step_key"]),
    "agent_tool_calls": frozenset(["idempotency_key_hash"]),
    "ai_activity_events": frozenset(["idempotency_key"]),
    "ai_security_issue_notes": frozenset(["author_user_id"]),
    "data_scan_runs": frozenset(["idempotency_key"]),
    "auth_refresh_sessions": frozenset(["auth_method"]),
    "automation_runs": frozenset(["fingerprint", "input_tokens", "output_tokens", "tick_key"]),
    "automations": frozenset(["recipe_key"]),
    "billing_plans": frozenset(["plan_key"]),
    "billing_subscriptions": frozenset(["plan_key"]),
    "chat_messages": frozenset(["token_input_count", "token_output_count"]),
    "collection_ai_response_policy_overrides": frozenset(
        ["grounded_verification_mode", "grounded_verification_threshold"]
    ),
    "connector_credentials": frozenset(["auth_type"]),
    "connector_oauth_states": frozenset(["provider_key"]),
    "connector_providers": frozenset(["auth_type", "key"]),
    "document_chunks": frozenset(["chunk_hash", "token_count"]),
    "document_link_keys": frozenset(["key_hash"]),
    "document_references": frozenset(["mention_hash"]),
    "document_versions": frozenset(["content_hash", "extraction_hash"]),
    "documents": frozenset(["storage_object_key"]),
    "evaluation_results": frozenset(["input_tokens", "output_tokens"]),
    "evaluation_run_items": frozenset(["question_hash"]),
    "evaluation_runs": frozenset(
        [
            "config_hash",
            "fingerprint",
            "model_profile_key",
            "total_input_tokens",
            "total_output_tokens",
        ]
    ),
    "external_item_access": frozenset(["access_hash"]),
    "external_items": frozenset(["acl_hash", "content_hash"]),
    "feature_permissions": frozenset(["feature_key"]),
    "org_ai_response_policies": frozenset(
        ["grounded_verification_mode", "grounded_verification_threshold"]
    ),
    "org_model_profiles": frozenset(["fallback_provider_key", "max_tokens"]),
    "org_model_provider_settings": frozenset(["max_tokens", "own_keys_only", "token_profile"]),
    "org_provider_credential_events": frozenset(["credential_id"]),
    "org_sso_configs": frozenset(["idp_certificate"]),
    "organization_governance_policies": frozenset(["max_total_tokens"]),
    "outbox_messages": frozenset(["dedupe_key"]),
    "prompt_templates": frozenset(["template_key"]),
    "report_events": frozenset(["idempotency_key"]),
    "role_permissions": frozenset(["permission_key"]),
    "safety_eval_runs": frozenset(["pass_count"]),
    "source_acl_mappings": frozenset(["acl_hash"]),
    "source_documents": frozenset(["content_hash"]),
    "usage_events": frozenset(
        [
            "cached_input_tokens",
            "credential_source",
            "input_tokens",
            "output_tokens",
            "provider_key",
        ]
    ),
}


def looks_secret(table: str, column: str) -> bool:
    """True when ``column`` of ``table`` looks like a secret and is not a reviewed exception."""
    if column in NON_SECRET_COLUMNS.get(table, frozenset()):
        return False
    return SECRET_COLUMN_PATTERN.search(column) is not None
