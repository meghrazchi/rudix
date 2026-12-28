"""Portability registry entries: tenant data, governance (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    Policy,
    TableEntry,
    child,
    drop,
    json_refs,
    redact,
    reissue,
    tenant,
)

GOVERNANCE: tuple[TableEntry, ...] = (
    tenant(
        "audit_logs",
        users=("user_id",),
        rules={"metadata": drop("free-form event detail, may hold secrets or auth refs")},
    ),
    tenant("authorization_conflicts", users=("user_id",)),
    tenant("authorization_decision_logs", users=("user_id",)),
    child(
        "collection_ai_response_policy_overrides",
        (("collection_id", "collections"),),
        users=("updated_by_id",),
    ),
    child("custom_role_permissions", (("custom_role_id", "custom_roles"),)),
    tenant("custom_roles", users=("created_by_id",)),
    # 1.9.0 (AI Protect): activity and engine state describe this installation; the issues
    # built from them travel (R19-04).
    tenant(
        "ai_activity_events",
        policy=Policy.SKIP,
        note="short-lived security telemetry, kept on the source installation",
    ),
    tenant(
        "ai_security_policies",
        users=("created_by_id", "updated_by_id"),
        rules={"thresholds": json_refs(("$.topic_ids[*]", "content_detectors"))},
    ),
    tenant(
        "ai_security_issues",
        users=("actor_user_id", "assignee_user_id"),
        rules={
            "resource_ids": json_refs(("$[*]", "documents")),
            "out_of_scope_resource_ids": json_refs(("$[*]", "documents")),
            # The target organization numbers its events from 1 again: a kept position would
            # make its engine take new activity for judged activity.
            "last_event_sequence": drop("position in the event log of the source"),
            "correlation_key": reissue("names a run, session, or user of the source"),
            "agent_run_id": drop("run of the source installation"),
            "chat_session_id": drop("session of the source installation"),
        },
    ),
    tenant(
        "ai_security_issue_events",
        policy=Policy.SKIP,
        note="links to ai_activity_events rows, which stay on the source installation",
    ),
    tenant("ai_security_issue_notes", users=("author_user_id",)),
    tenant("ai_security_engine_state", policy=Policy.SKIP, note="engine cursor, rebuilt"),
    tenant(
        "ai_security_daily_stats",
        policy=Policy.SKIP,
        note="counts of what the engine of this installation did",
    ),
    # 1.9.0 (R19-05, R19-06): detectors, scan policies, and findings travel; rescans do not.
    tenant("content_detectors", users=("created_by_id", "updated_by_id")),
    tenant("content_findings", users=("reviewed_by_id",)),
    tenant(
        "data_scan_policies",
        users=("created_by_id", "updated_by_id"),
        rules={
            "detector_ids": json_refs(("$[*]", "content_detectors")),
            "collection_ids": json_refs(("$[*]", "collections")),
            "source_ids": json_refs(("$[*]", "external_sources")),
        },
    ),
    tenant(
        "data_scan_runs",
        policy=Policy.SKIP,
        users=("requested_by_id",),
        note="progress of rescans on this installation",
    ),
    # 1.9.0 (AI Protect): scope labels travel with the collections and sources they mark.
    tenant("data_scope_assignments", users=("created_by_id",)),
    tenant("data_scope_labels", users=("created_by_id",)),
    tenant("data_scope_metadata_rules"),
    tenant("email_delivery_logs", users=("user_id",)),
    tenant("incident_notes", users=("created_by_id",)),
    tenant("incidents", users=("created_by_id",)),
    tenant("org_ai_security_settings", users=("updated_by_id",)),
    tenant("org_ai_response_policies", users=("created_by_id", "updated_by_id")),
    tenant(
        "org_domain_verifications",
        users=("created_by_id",),
        rules={
            "verification_token": reissue("DNS verification token"),
        },
    ),
    tenant("org_feature_flag_overrides", users=("overridden_by_user_id",)),
    tenant("org_freshness_policies"),
    tenant("org_login_policies", users=("updated_by_id",)),
    tenant(
        "org_mcp_policies",
        users=("updated_by_user_id",),
        rules={
            "allowed_collections": json_refs(("$[*]", "collections")),
        },
    ),
    tenant("org_model_profile_change_log", users=("changed_by_id",)),
    tenant("org_model_profiles", users=("updated_by_id",)),
    tenant("org_model_provider_change_log", users=("changed_by_id",)),
    tenant("org_model_provider_settings", users=("updated_by_id",)),
    tenant(
        "org_observability_settings",
        users=("updated_by_id",),
        rules={
            "encrypted_langfuse_public_key": redact("Langfuse key, needs_rotation"),
            "encrypted_langfuse_secret_key": redact("Langfuse key, needs_rotation"),
            "encryption_key_id": redact("key id of dropped secret"),
            "encryption_algorithm": redact("algorithm of dropped secret"),
            "public_key_last4": redact("key hint"),
        },
    ),
    tenant(
        "org_provider_credential_events",
        users=("actor_user_id",),
        rules={
            "secret_fingerprint": drop("credential fingerprint"),
        },
    ),
    tenant(
        "org_provider_credentials",
        users=("created_by_id", "updated_by_id"),
        rules={
            "encrypted_secret": redact("model credential, needs_rotation"),
            "encryption_key_id": redact("key id of dropped secret"),
            "secret_fingerprint": redact("credential fingerprint"),
            "secret_last4": redact("credential hint"),
        },
        status_override={"status": "revoked"},
    ),
    tenant("org_quota_change_log", users=("changed_by_id",)),
    tenant("org_quota_override", users=("created_by_id", "target_user_id")),
    tenant("org_quota_policy", users=("updated_by_id",)),
    tenant("org_quota_usage"),
    tenant(
        "org_scim_configs",
        users=("created_by_id", "updated_by_id"),
        rules={
            "token_hash": reissue("SCIM token, needs_rotation"),
            "token_hint": redact("token hint"),
        },
    ),
    tenant("org_sso_configs", users=("created_by_id", "updated_by_id")),
    tenant(
        "organization_governance_policies",
        users=("updated_by_user_id",),
        rules={"external_mcp_servers": drop("server URLs and auth refs of the old environment")},
    ),
    tenant("policy_evaluation_logs", users=("user_id",)),
    tenant("report_events", users=("user_id",)),
    tenant("resource_access_denies", users=("created_by_user_id", "user_id")),
    tenant("resource_access_grants", users=("created_by_user_id", "user_id")),
    tenant(
        "usage_events",
        users=("user_id",),
        rules={"metadata": drop("free-form detail, may hold provider or auth refs")},
    ),
)
