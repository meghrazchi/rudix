"""Portability registry entries: tenant data, agents (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    Policy,
    TableEntry,
    drop,
    json_refs,
    reissue,
    tenant,
)

# AU-02: settings travel, always paused, so an import never starts a run or costs money.
# Results show what their owner could read in the source installation and stay there.
AUTOMATIONS: tuple[TableEntry, ...] = (
    tenant(
        "automations",
        users=("owner_id",),
        rules={
            "settings": json_refs(
                ("$.scope.collection_ids[*]", "collections"),
                ("$.scope.document_ids[*]", "documents"),
                ("$.scope.connection_ids[*]", "connector_connections"),
            ),
            "memory": drop("what the source installation reported"),
            "next_run_at": drop("an imported automation is paused"),
            "last_run_at": drop("history of the source installation"),
            "last_success_at": drop("history of the source installation"),
            "last_news_at": drop("history of the source installation"),
            "last_outcome_code": drop("history of the source installation"),
            "last_fingerprint": drop("computed from IDs of the source installation"),
            "idempotency_key": drop("request key of the source installation"),
            "request_hash": drop("request key of the source installation"),
        },
        status_override={"status": "paused", "pause_reason": "imported"},
    ),
    tenant("automation_runs", policy=Policy.SKIP, note="run history of this installation"),
    tenant(
        "automation_seen_documents",
        policy=Policy.SKIP,
        note="memory of the last run; an imported automation starts with an empty one",
    ),
    tenant(
        "automation_org_settings",
        policy=Policy.SKIP,
        note="budget and switch are decided per installation",
    ),
    tenant(
        "automation_results",
        policy=Policy.SKIP,
        users=("owner_id",),
        note="private content with the permissions of the source installation",
    ),
    tenant("automation_result_parts", policy=Policy.SKIP, note="see automation_results"),
    tenant("automation_result_sources", policy=Policy.SKIP, note="see automation_results"),
    tenant(
        "automation_result_reads",
        policy=Policy.SKIP,
        users=("user_id",),
        note="see automation_results",
    ),
)

AGENTS: tuple[TableEntry, ...] = (
    tenant("agent_approvals", users=("decided_by_user_id", "requested_by_user_id")),
    tenant("agent_runs", users=("user_id",)),
    tenant("agent_steps", users=("user_id",)),
    tenant(
        "agent_tool_calls",
        users=("user_id",),
        rules={"arguments": drop("tool arguments may hold secrets or protected text")},
    ),
    tenant("agent_tool_policy_overrides", users=("updated_by_user_id",)),
    tenant("agent_trace_retention_policies", users=("updated_by_user_id",)),
    tenant(
        "agent_trace_share_tokens",
        users=("created_by_user_id",),
        rules={
            "token_hash": reissue("share token, holder must be re-shared"),
        },
    ),
    tenant("org_workflows", users=("created_by_id",)),
    *AUTOMATIONS,
)
