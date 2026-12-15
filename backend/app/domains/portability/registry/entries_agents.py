"""Portability registry entries: tenant data, agents (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    TableEntry,
    drop,
    reissue,
    tenant,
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
)
