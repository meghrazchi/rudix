"""PostgreSQL Row-Level Security (RLS) policy definitions for multi-tenant tables."""

from __future__ import annotations

import re

_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]*$")

TENANT_RLS_POLICY_NAME = "tenant_isolation_policy"

TENANT_RLS_TABLES: tuple[str, ...] = (
    "documents",
    "collections",
    "chat_sessions",
    "connector_connections",
    "external_items",
    "api_keys",
    "service_accounts",
    "audit_logs",
    "usage_events",
    "verified_answers",
    "answer_shares",
    "report_events",
)


def _validate_identifier(identifier: str) -> str:
    if not _IDENTIFIER_RE.match(identifier):
        raise ValueError(f"Unsafe SQL identifier: {identifier!r}")
    return identifier


def build_enable_rls_sql(table_name: str) -> tuple[str, str, str]:
    """Return DDL statements to enable PostgreSQL RLS and create tenant policy on `table_name`."""
    safe_table = _validate_identifier(table_name)
    condition = (
        "NULLIF(current_setting('app.current_organization_id', true), '') IS NULL "
        "OR organization_id = "
        "NULLIF(current_setting('app.current_organization_id', true), '')::uuid"
    )
    enable_sql = f"ALTER TABLE {safe_table} ENABLE ROW LEVEL SECURITY"
    drop_existing_sql = f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {safe_table}"
    create_policy_sql = (
        f"CREATE POLICY {TENANT_RLS_POLICY_NAME} ON {safe_table} "
        f"USING ({condition}) WITH CHECK ({condition})"
    )
    return enable_sql, drop_existing_sql, create_policy_sql


def build_disable_rls_sql(table_name: str) -> tuple[str, str]:
    """Return DDL statements to drop the tenant policy and disable PostgreSQL RLS on `table_name`."""
    safe_table = _validate_identifier(table_name)
    drop_policy_sql = f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {safe_table}"
    disable_sql = f"ALTER TABLE {safe_table} DISABLE ROW LEVEL SECURITY"
    return drop_policy_sql, disable_sql


# --- R04-08: mode-aware policies -------------------------------------------------------
# The legacy names above stay frozen because migration 20260715_0001 imports them at run
# time. Migration 20261127_0004 copies the lists below as literals; keep them in sync
# (tests/test_rls_coverage.py checks both directions).

_SETTING_ORG = "NULLIF(current_setting('app.current_organization_id', true), '')"
_SETTING_MODE = "COALESCE(current_setting('app.rls_mode', true), '')"

# Tables read before a tenant is known (credential, token and share lookups, SSO and SCIM
# discovery, OAuth state, bot inbound events, the public status page). Their policy keeps
# the legacy condition: an unset tenant sees all rows, a bound tenant sees only its own.
# The 0.4.0 list is frozen (migration 20261127_0004 copies it); later tables go into the
# per-release tuple their migration created, and ``RLS_LOOKUP_TABLES`` combines them.
RLS_LOOKUP_TABLES_0_4_0: tuple[str, ...] = (
    "api_keys",
    "service_accounts",
    "service_account_tokens",
    "organization_invitations",
    "chat_shares",
    "answer_shares",
    "agent_trace_share_tokens",
    "org_sso_configs",
    "org_domain_verifications",
    "org_scim_configs",
    "bot_installations",
    "bot_user_mappings",
    "connector_oauth_states",
    "incidents",
    "incident_notes",
)

# 0.9.0: read before a tenant is bound (token lookups, login policy, billing webhooks).
# Migration 20261129_0001 created the first, 20261129_0002 the second, 20261129_0003 the rest.
RLS_LOOKUP_TABLES_0_9_0: tuple[str, ...] = (
    "auth_one_time_tokens",
    "org_login_policies",
    "billing_customers",
    "billing_subscriptions",
    "billing_webhook_events",
)

RLS_LOOKUP_TABLES: tuple[str, ...] = RLS_LOOKUP_TABLES_0_4_0 + RLS_LOOKUP_TABLES_0_9_0

# User-scoped identity tables. One user spans several organizations (home organization on
# ``users``, one ``organization_members`` row and refresh sessions per organization), and a
# request bound to organization B must still read the user, list every membership for the
# workspace switcher, and revoke the user's sessions in every organization (logout-all,
# password change). A tenant policy would hide those rows, so these tables get no policy
# and keep RLS disabled, as before; the ORM guard exempts ``User`` and
# ``OrganizationMember`` for the same reason.
RLS_IDENTITY_TABLES: tuple[str, ...] = (
    "users",
    "organization_members",
    "auth_refresh_sessions",
)

# Every other table with an ``organization_id`` column. In ``strict`` mode an unset tenant
# sees no rows and cannot write. The 0.4.0 list is frozen (migration 20261127_0004 copies it);
# tables added later go into the per-release tuple their migration created.
RLS_STRICT_TABLES_0_4_0: tuple[str, ...] = (
    "ab_experiments",
    "activity_timeline_events",
    "agent_approvals",
    "agent_runs",
    "agent_steps",
    "agent_tool_calls",
    "agent_tool_policy_overrides",
    "agent_trace_retention_policies",
    "audit_logs",
    "authorization_conflicts",
    "authorization_decision_logs",
    "chat_sessions",
    "collections",
    "connector_connections",
    "connector_credentials",
    "connector_permission_reviews",
    "connector_sync_conflicts",
    "connector_sync_jobs",
    "connector_sync_runs",
    "custom_roles",
    "document_metadata",
    "document_versions",
    "documents",
    "email_delivery_logs",
    "evaluation_sets",
    "external_item_tombstones",
    "external_items",
    "external_sources",
    "failed_job_audit_logs",
    "failed_jobs",
    "feedback_review_items",
    "message_feedback",
    "metadata_audit_log",
    "metadata_fields",
    "notifications",
    "org_ai_response_policies",
    "org_feature_flag_overrides",
    "org_freshness_policies",
    "org_mcp_policies",
    "org_model_profile_change_log",
    "org_model_profiles",
    "org_model_provider_change_log",
    "org_model_provider_settings",
    "org_quota_change_log",
    "org_quota_override",
    "org_quota_policy",
    "org_quota_usage",
    "org_workflows",
    "organization_chunking_profiles",
    "organization_governance_policies",
    "pipeline_runs",
    "policy_evaluation_logs",
    "prompt_templates",
    "quality_gates",
    "query_knowledge_gaps",
    "rag_profile_collection_overrides",
    "rag_profiles",
    "report_events",
    "resource_access_denies",
    "resource_access_grants",
    "safety_eval_cases",
    "safety_eval_runs",
    "source_acl_mappings",
    "source_documents",
    "source_references",
    "usage_events",
    "user_memory_preferences",
    "user_notification_preferences",
    "verified_answers",
    "webhook_deliveries",
    "webhooks",
    "workspace_portability_jobs",
)

# 0.6.0: migration 20261128_0001 created the first two, 20261128_0002 the next two.
RLS_STRICT_TABLES_0_6_0: tuple[str, ...] = (
    "document_processing_stages",
    "document_stage_artifacts",
    "outbox_messages",
    "vector_index_generation_documents",
)

# 0.9.0: migration 20261129_0003 created it.
RLS_STRICT_TABLES_0_9_0: tuple[str, ...] = ("billing_invoices",)

# 1.1.0: migration 20261201_0001 created the first two (organization-owned model provider
# keys), 20261202_0001 the next two (per-organization embedding generations, R11-08),
# 20261203_0002 the last (an organization's own Langfuse project, R11-10).
RLS_STRICT_TABLES_1_1_0: tuple[str, ...] = (
    "org_provider_credentials",
    "org_provider_credential_events",
    "org_embedding_generations",
    "org_embedding_generation_documents",
    "org_observability_settings",
)

# 1.4.0: migration 20261204_0002 created it (references found in document text, R14-05).
RLS_STRICT_TABLES_1_4_0: tuple[str, ...] = ("document_references",)

# 1.8.0: migration 20261216_0001 gave the two existing evaluation tables an ``organization_id``
# (backfilled from the dataset) and created the run item table (R18-01).
RLS_STRICT_TABLES_1_8_0: tuple[str, ...] = (
    "evaluation_runs",
    "evaluation_run_items",
    "evaluation_results",
)

# 1.8.0 (R18-06): migration 20261216_0004 created the judge cache, the calibration tables and
# the item reviews.
RLS_STRICT_TABLES_1_8_0_JUDGE: tuple[str, ...] = (
    "evaluation_judge_cache",
    "evaluation_calibration_examples",
    "evaluation_judge_calibrations",
    "evaluation_item_reviews",
)

# 1.8.0 (R18-07): migration 20261216_0005 created the pinned reference runs.
RLS_STRICT_TABLES_1_8_0_REFERENCE: tuple[str, ...] = ("evaluation_reference_runs",)

# 1.8.0 (R18-11): migration 20261216_0006 created the evaluation schedules.
RLS_STRICT_TABLES_1_8_0_SCHEDULE: tuple[str, ...] = ("evaluation_schedules",)

# 1.9.0 (AI Protect): migration 20261220_0001 created the first three (scope labels, R19-01),
# 20261220_0002 the activity events, engine state, and settings (R19-02), 20261220_0003 the
# policies, issues, and evidence links (R19-03), 20261220_0004 the notes (R19-04),
# 20261220_0009 the daily counts (R19-08).
RLS_STRICT_TABLES_1_9_0: tuple[str, ...] = (
    "data_scope_labels",
    "data_scope_assignments",
    "data_scope_metadata_rules",
    "ai_activity_events",
    "ai_security_engine_state",
    "org_ai_security_settings",
    "ai_security_policies",
    "ai_security_issues",
    "ai_security_issue_events",
    "ai_security_issue_notes",
    "content_detectors",
    "data_scan_policies",
    "content_findings",
    "data_scan_runs",
    "ai_security_daily_stats",
)

# Connector expansion (C0a): migration 20261227_0002 created them (who sees a synced item).
RLS_STRICT_TABLES_CONNECTOR_ACCESS: tuple[str, ...] = (
    "external_principals",
    "external_group_members",
    "external_item_access",
    "external_item_readers",
)

# Migration 20261228_0002 created them (relations between documents).
RLS_STRICT_TABLES_DOCUMENT_RELATIONS: tuple[str, ...] = (
    "document_relations",
    "document_link_keys",
)

# Automations (AU-02): migration 20261228_0004 created them.
RLS_STRICT_TABLES_AUTOMATIONS: tuple[str, ...] = (
    "automations",
    "automation_runs",
    "automation_seen_documents",
    "automation_org_settings",
    "automation_results",
    "automation_result_parts",
    "automation_result_sources",
    "automation_result_reads",
)

# Migration 20261228_0009 created it (a member's own account at a connected source).
RLS_STRICT_TABLES_ACCOUNT_LINKS: tuple[str, ...] = ("connector_account_links",)

RLS_STRICT_TABLES: tuple[str, ...] = (
    RLS_STRICT_TABLES_0_4_0
    + RLS_STRICT_TABLES_0_6_0
    + RLS_STRICT_TABLES_0_9_0
    + RLS_STRICT_TABLES_1_1_0
    + RLS_STRICT_TABLES_1_4_0
    + RLS_STRICT_TABLES_1_8_0
    + RLS_STRICT_TABLES_1_8_0_JUDGE
    + RLS_STRICT_TABLES_1_8_0_REFERENCE
    + RLS_STRICT_TABLES_1_8_0_SCHEDULE
    + RLS_STRICT_TABLES_1_9_0
    + RLS_STRICT_TABLES_CONNECTOR_ACCESS
    + RLS_STRICT_TABLES_DOCUMENT_RELATIONS
    + RLS_STRICT_TABLES_AUTOMATIONS
    + RLS_STRICT_TABLES_ACCOUNT_LINKS
)

# Tables that carry a tenant column but no policy yet (0.6.0, R06-09). Existing rows are
# NULL until the backfill (``documents.chunks.backfill_tenant``) finishes; a policy before
# then would hide them. The operator step ``deploy/sql/document_chunks_not_null.sql`` adds
# NOT NULL and the strict policy; a later release then moves the table to a strict list.
# The ORM guard exempts these models for the same reason
# (``tenant_context._PENDING_TENANT_MODEL_NAMES``). Never overlaps the policy lists.
RLS_PENDING_TABLES: tuple[str, ...] = ("document_chunks",)

LEGACY_RLS_CONDITION = f"{_SETTING_ORG} IS NULL OR organization_id = {_SETTING_ORG}::uuid"
STRICT_RLS_CONDITION = (
    f"organization_id = {_SETTING_ORG}::uuid "
    f"OR ({_SETTING_ORG} IS NULL AND {_SETTING_MODE} <> 'strict')"
)


def _build_policy_sql(table_name: str, condition: str) -> tuple[str, str, str]:
    safe_table = _validate_identifier(table_name)
    return (
        f"ALTER TABLE {safe_table} ENABLE ROW LEVEL SECURITY",
        f"DROP POLICY IF EXISTS {TENANT_RLS_POLICY_NAME} ON {safe_table}",
        (
            f"CREATE POLICY {TENANT_RLS_POLICY_NAME} ON {safe_table} "
            f"USING ({condition}) WITH CHECK ({condition})"
        ),
    )


def build_strict_policy_sql(table_name: str) -> tuple[str, str, str]:
    """DDL for a policy that denies an unset tenant when ``app.rls_mode = 'strict'``."""
    return _build_policy_sql(table_name, STRICT_RLS_CONDITION)


def build_lookup_policy_sql(table_name: str) -> tuple[str, str, str]:
    """DDL for a pre-auth lookup table: an unset tenant is never denied."""
    return _build_policy_sql(table_name, LEGACY_RLS_CONDITION)
