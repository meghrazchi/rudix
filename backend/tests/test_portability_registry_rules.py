"""Registry rule gates: identity scope, secrets, JSON review, post-import overrides (R17-01)."""

from __future__ import annotations

import re

from sqlalchemy import JSON, CheckConstraint, Table, UniqueConstraint

import app.models  # noqa: F401  (register every model)
from app.db.base import Base
from app.domains.portability.registry import (
    REVIEWED_JSON_COLUMNS,
    Policy,
    RuleKind,
    Scope,
    get_entry,
    iter_entries,
)

SECRET_KINDS = {RuleKind.DROP, RuleKind.REDACT, RuleKind.REISSUE}


def _tables() -> dict[str, Table]:
    return {t.name: t for t in Base.metadata.tables.values()}


def _unique_column_sets(table: Table) -> list[set[str]]:
    sets = [
        {c.name for c in k.columns} for k in table.constraints if isinstance(k, UniqueConstraint)
    ]
    sets += [{c.name for c in i.columns} for i in table.indexes if i.unique]
    sets += [{c.name} for c in table.columns if c.unique]
    return sets


# --- identity scope and nullable organization ids --------------------------------------


def test_exported_identity_tables_have_a_membership_scope() -> None:
    tables = _tables()
    for entry in iter_entries():
        if entry.scope is not Scope.IDENTITY or entry.policy is not Policy.EXPORT:
            assert entry.via is None, entry.table
            continue
        org = tables[entry.table].c.get("organization_id")
        if entry.via is None:
            assert org is not None and not org.nullable, entry.table
            continue
        via = get_entry(entry.via.table)
        assert via.policy is Policy.EXPORT, entry.table
        via_table = tables[via.table]
        assert not via_table.c.organization_id.nullable, entry.table
        targets = {fk.column.table.name for fk in via_table.c[entry.via.column].foreign_keys}
        assert targets == {entry.table}, entry.table


def test_users_are_scoped_by_membership() -> None:
    users = get_entry("users")
    assert users.via is not None
    assert (users.via.table, users.via.column) == ("organization_members", "user_id")


def test_nullable_organization_columns_are_explicitly_ruled() -> None:
    nullable_org = []
    for name, table in _tables().items():
        org = table.c.get("organization_id")
        if org is None or not org.nullable:
            continue
        entry = get_entry(name)
        if entry.policy is not Policy.EXPORT:
            continue  # skipped tables never travel, so the filter does not matter
        # exported rows need a trustworthy organization id or a parent / membership anchor
        assert entry.scope in (Scope.TENANT_CHILD, Scope.IDENTITY), name
        assert entry.rule_for("organization_id").kind is RuleKind.TARGET_ORG, name
        nullable_org.append(name)
    # 1.8.0 (R18-01): runs and results are nullable until the contract migration.
    assert nullable_org == ["document_chunks", "evaluation_runs", "evaluation_results", "users"]
    for entry in iter_entries():
        if entry.scope is Scope.TENANT and entry.table != "organizations":
            assert not _tables()[entry.table].c.organization_id.nullable, entry.table


def test_users_drop_source_bound_and_ephemeral_columns() -> None:
    users = get_entry("users")
    for column in (
        "scim_external_id",
        "failed_login_attempts",
        "account_locked_at",
        "account_locked_until",
        "email_verified_at",
        "hashed_password",
    ):
        assert users.rule_for(column).kind is RuleKind.DROP, column
    assert users.rule_for("external_auth_id").kind is RuleKind.REISSUE
    assert users.rule_for("organization_id").kind is RuleKind.TARGET_ORG
    assert users.status_override == {"provisioned_by": "manual"}


def test_document_chunks_drop_derived_and_environment_columns() -> None:
    chunks = get_entry("document_chunks")
    for column in ("text_search_vector", "fts_vector", "qdrant_point_id"):
        assert chunks.rule_for(column).kind is RuleKind.DROP, column
    assert chunks.scope is Scope.TENANT_CHILD
    assert chunks.parent[0].parent_table == "documents"


# --- secrets ---------------------------------------------------------------------------


def test_unique_redact_or_reissue_columns_are_reissued() -> None:
    tables = _tables()
    checked = 0
    for entry in iter_entries():
        for name, rule in entry.columns.items():
            if rule.kind not in (RuleKind.REDACT, RuleKind.REISSUE):
                continue
            unique = any(name in cols for cols in _unique_column_sets(tables[entry.table]))
            if unique:
                assert rule.kind is RuleKind.REISSUE, f"{entry.table}.{name} is unique"
                checked += 1
    assert checked > 0


def test_last_used_ips_are_dropped() -> None:
    for table in ("api_keys", "service_account_tokens"):
        assert get_entry(table).rule_for("last_used_ip").kind is RuleKind.DROP


def test_json_columns_are_reviewed_or_ruled() -> None:
    unreviewed = []
    present: dict[str, set[str]] = {}
    for entry in iter_entries():
        if entry.policy is not Policy.EXPORT:
            continue
        for column in _tables()[entry.table].columns:
            if not isinstance(column.type, JSON):
                continue
            if entry.rule_for(column.name).kind is RuleKind.EXPORT:
                present.setdefault(entry.table, set()).add(column.name)
                if column.name not in REVIEWED_JSON_COLUMNS.get(entry.table, frozenset()):
                    unreviewed.append(f"{entry.table}.{column.name}")
    assert unreviewed == []
    # the reviewed list has no stale entries (removed, renamed or now ruled columns)
    assert {t: set(c) for t, c in REVIEWED_JSON_COLUMNS.items()} == present


def test_risky_json_columns_are_not_exported_as_is() -> None:
    risky = {
        "connector_connections": "sync_cursor",
        "bot_installations": "config",
        "external_sources": "config",
        "organization_governance_policies": "external_mcp_servers",
        "webhook_deliveries": "payload",
        "agent_tool_calls": "arguments",
        "usage_events": "metadata",
        "audit_logs": "metadata",
    }
    for table, column in risky.items():
        assert get_entry(table).rule_for(column).kind in SECRET_KINDS, f"{table}.{column}"
        assert column not in REVIEWED_JSON_COLUMNS.get(table, frozenset())


# --- post-import status overrides ------------------------------------------------------

OVERRIDDEN = {
    "api_keys",
    "service_account_tokens",
    "connector_credentials",
    "webhooks",
    "org_provider_credentials",
    "bot_installations",
    "automations",
    "users",
}


def test_secret_bearing_rows_are_overridden_after_import() -> None:
    overridden = {e.table for e in iter_entries() if e.status_override}
    assert overridden == OVERRIDDEN
    for table in OVERRIDDEN - {"users"}:
        assert "status" in get_entry(table).status_override
    assert get_entry("connector_credentials").status_override["is_current"] is False


def test_status_overrides_are_valid_for_their_columns() -> None:
    tables = _tables()
    for entry in iter_entries():
        for name, value in entry.status_override.items():
            column = tables[entry.table].c[name]
            assert isinstance(value, column.type.python_type), f"{entry.table}.{name}"
            assert entry.rule_for(name).kind is RuleKind.EXPORT, f"{entry.table}.{name}"
            for check in tables[entry.table].constraints:
                if not isinstance(check, CheckConstraint):
                    continue
                match = re.match(rf"{name} IN \((.*)\)$", str(check.sqltext))
                if match:
                    allowed = {v.strip().strip("'") for v in match.group(1).split(",")}
                    assert value in allowed, f"{entry.table}.{name}={value!r}"
