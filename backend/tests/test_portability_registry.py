"""Portability registry CI gate and helper tests (R17-01).

A new ORM table or column without a registry entry fails the build.
"""

from __future__ import annotations

import importlib.util
import random
from pathlib import Path

import pytest
from sqlalchemy import Table

import app.models  # noqa: F401  (register every model)
from app.db.base import Base
from app.db.rls import RLS_IDENTITY_TABLES
from app.domains.portability.registry import (
    NON_SECRET_COLUMNS,
    SECRET_COLUMN_PATTERN,
    ColumnRule,
    FkEdge,
    Policy,
    RuleKind,
    Scope,
    exported_tables,
    fk_edges,
    get_entry,
    iter_entries,
    load_order,
    looks_secret,
    table_names,
)
from app.domains.portability.registry.coverage_doc import render_coverage
from app.domains.portability.registry.model import json_refs, object_ref

BACKEND = Path(__file__).resolve().parent.parent
COVERAGE_DOC = BACKEND.parent / "docs" / "api" / "PORTABILITY_COVERAGE.md"
SECRET_KINDS = {RuleKind.DROP, RuleKind.REDACT, RuleKind.REISSUE}


def _tables() -> dict[str, Table]:
    # An alias key may point at the same table; the table name is what the database sees.
    return {t.name: t for t in Base.metadata.tables.values()}


# --- classification gate ---------------------------------------------------------------


def test_every_table_is_classified_and_no_entry_is_stale() -> None:
    metadata_tables = set(_tables())
    registry = table_names()
    assert metadata_tables - registry == set(), "tables without a portability entry"
    assert registry - metadata_tables == set(), "entries for tables that do not exist"


def test_entry_columns_exist() -> None:
    for entry in iter_entries():
        columns = {c.name for c in _tables()[entry.table].columns}
        assert set(entry.columns) <= columns, entry.table


def test_secret_looking_columns_are_ruled() -> None:
    offenders = []
    for name, table in _tables().items():
        entry = get_entry(name)
        for column in table.columns:
            if (
                looks_secret(name, column.name)
                and entry.rule_for(column.name).kind not in SECRET_KINDS
            ):
                offenders.append(f"{name}.{column.name}")
    assert offenders == []


def test_dropped_columns_are_nullable_or_defaulted() -> None:
    for entry in iter_entries():
        for name, rule in entry.columns.items():
            if rule.kind is RuleKind.DROP:
                col = _tables()[entry.table].c[name]
                has_default = col.default is not None or col.server_default is not None
                assert col.nullable or has_default, f"{entry.table}.{name}"


def test_non_secret_allowlist_is_not_stale_or_ruled() -> None:
    tables = _tables()
    for table, names in NON_SECRET_COLUMNS.items():
        assert names <= {c.name for c in tables[table].columns}, table
        for name in names:
            assert SECRET_COLUMN_PATTERN.search(name), f"{table}.{name} needs no allowlist"
            assert get_entry(table).rule_for(name).kind not in SECRET_KINDS, f"{table}.{name}"


def test_foreign_keys_target_a_transferable_table() -> None:
    offenders = []
    for name, table in _tables().items():
        entry = get_entry(name)
        for column in table.columns:
            for fk in column.foreign_keys:
                target = get_entry(fk.column.table.name)
                ok = (
                    target.policy in (Policy.EXPORT, Policy.REFERENCE_ONLY)
                    or entry.policy is Policy.SKIP
                    or entry.rule_for(column.name).nullable_on_import
                )
                if not ok:
                    offenders.append(f"{name}.{column.name} -> {target.table}")
    assert offenders == []


def test_user_foreign_keys_are_remapped() -> None:
    offenders = []
    for name, table in _tables().items():
        for column in table.columns:
            if any(fk.column.table.name == "users" for fk in column.foreign_keys):
                kind = get_entry(name).rule_for(column.name).kind
                if kind is not RuleKind.REMAP_USER:
                    offenders.append(f"{name}.{column.name}")
    assert offenders == []


def test_tenant_child_parent_paths_are_valid_fk_chains() -> None:
    tables = _tables()
    for entry in iter_entries():
        if entry.scope is not Scope.TENANT_CHILD:
            assert entry.parent == (), entry.table
            continue
        assert entry.parent, entry.table
        org = tables[entry.table].c.get("organization_id")
        if org is not None:  # a nullable org column is not a safe filter: the parent decides
            assert org.nullable, entry.table
            assert get_entry(entry.table).rule_for("organization_id").kind is RuleKind.TARGET_ORG
        current = entry.table
        for hop in entry.parent:
            fks = tables[current].c[hop.fk_column].foreign_keys
            assert {fk.column.table.name for fk in fks} == {hop.parent_table}, entry.table
            current = hop.parent_table
        assert "organization_id" in tables[current].c, entry.table


def test_org_scoped_tables_are_not_tenant_child() -> None:
    for entry in iter_entries():
        if entry.scope is Scope.TENANT_CHILD:
            continue
        has_org = "organization_id" in _tables()[entry.table].c
        if entry.scope is Scope.TENANT and entry.table != "organizations":
            assert has_org, entry.table


def test_scope_policy_consistency() -> None:
    for entry in iter_entries():
        if entry.scope is Scope.EPHEMERAL:
            assert entry.policy is Policy.SKIP, entry.table
        if entry.policy is Policy.REFERENCE_ONLY:
            assert entry.scope is Scope.INSTANCE, entry.table


def test_plan_classifications() -> None:
    for name in ("billing_plans", "connector_providers", "role_permissions", "feature_permissions"):
        assert get_entry(name).policy is Policy.REFERENCE_ONLY
    for name in ("billing_customers", "billing_subscriptions"):
        assert get_entry(name).policy is Policy.SKIP
    for name in (
        "auth_refresh_sessions",
        "outbox_messages",
        "failed_jobs",
        "organization_invitations",
    ):
        assert get_entry(name).scope is Scope.EPHEMERAL
    assert get_entry("documents").rule_for("storage_object_key").kind is RuleKind.OBJECT_REF
    assert get_entry("users").rule_for("avatar_url").kind is RuleKind.OBJECT_REF
    assert get_entry("users").rule_for("hashed_password").kind is RuleKind.DROP
    for name in ("user_mfa_factors", "user_mfa_recovery_codes"):
        assert get_entry(name).policy is Policy.SKIP


def test_rls_identity_tables_are_identity_or_ephemeral() -> None:
    for name in RLS_IDENTITY_TABLES:
        assert get_entry(name).scope in (Scope.IDENTITY, Scope.EPHEMERAL), name


# --- helpers ---------------------------------------------------------------------------


def test_lookup_iteration_and_exported_tables() -> None:
    entries = list(iter_entries())
    names = [e.table for e in entries]
    assert names == sorted(names)
    assert get_entry("documents").scope is Scope.TENANT
    with pytest.raises(KeyError):
        get_entry("no_such_table")
    exported = exported_tables()
    assert exported == sorted(exported)
    assert "documents" in exported
    assert "outbox_messages" not in exported
    assert "billing_plans" not in exported


def test_rule_for_defaults_to_export_and_constructors() -> None:
    entry = get_entry("documents")
    assert entry.rule_for("title").kind is RuleKind.EXPORT
    assert isinstance(entry.rule_for("storage_object_key"), ColumnRule)
    rule = json_refs(("$[*]", "users"))
    assert rule.kind is RuleKind.JSON_REFS
    assert rule.json_refs[0].target_table == "users"
    assert object_ref("x").reason == "x"
    refs = get_entry("answer_shares").rule_for("allowed_user_ids")
    assert refs.json_refs[0].path == "$[*]"


def test_looks_secret() -> None:
    assert looks_secret("api_keys", "token_hash")
    assert looks_secret("users", "hashed_password")
    assert looks_secret("users", "password_salt")
    assert looks_secret("x", "session_cookie")
    assert looks_secret("x", "totp_seed")
    assert not looks_secret("document_chunks", "token_count")
    assert not looks_secret("users", "title")
    # the allowlist is per table: the same column name elsewhere is still a secret
    assert not looks_secret("document_chunks", "chunk_hash")
    assert looks_secret("api_keys", "chunk_hash")


EXPECTED_DEFERRED = [
    ("document_chunks", "parent_chunk_id"),
    ("documents", "current_version_id"),
    ("documents", "duplicate_of_document_id"),
    ("documents", "superseded_by_document_id"),
    ("evaluation_runs", "parent_run_id"),
]


def test_load_order_for_real_metadata_defers_only_nullable_columns() -> None:
    edges = fk_edges(_tables().values())
    order, deferred = load_order(edges)
    assert sorted(order) == sorted(exported_tables())
    assert deferred == EXPECTED_DEFERRED
    for table, column in deferred:
        assert _tables()[table].c[column].nullable, (table, column)
    skipped = set(deferred)
    position = {t: i for i, t in enumerate(order)}
    for child, fks in edges.items():
        for fk in fks:
            if child in position and fk.parent in position and (child, fk.column) not in skipped:
                assert position[fk.parent] <= position[child], (child, fk)
                assert fk.parent != child or fk.nullable
    assert position["documents"] < position["document_versions"]


def test_load_order_small_graphs() -> None:
    def e(column: str, parent: str, nullable: bool = False) -> FkEdge:
        return FkEdge(column, parent, nullable)

    order, deferred = load_order(
        {"b": [e("a_id", "a")], "c": [e("b_id", "b")], "a": []}, ["c", "b", "a"]
    )
    assert order == ["a", "b", "c"]
    assert deferred == []
    order, deferred = load_order(
        {"a": [e("b_id", "b")], "b": [e("a_id", "a", True)], "c": [e("self_id", "c", True)]},
        ["a", "b", "c"],
    )
    assert order == ["b", "a", "c"]  # the NOT NULL edge a -> b is honoured
    assert deferred == [("b", "a_id"), ("c", "self_id")]
    # edges to tables outside the selection are ignored
    assert load_order({"a": [e("z_id", "zzz")]}, ["a"]) == (["a"], [])


def test_load_order_rejects_not_null_cycles_and_self_references() -> None:
    cycle = {"a": [FkEdge("b_id", "b", False)], "b": [FkEdge("a_id", "a", False)]}
    with pytest.raises(ValueError, match="NOT NULL"):
        load_order(cycle, ["a", "b"])
    with pytest.raises(ValueError, match="NOT NULL"):
        load_order({"a": [FkEdge("a_id", "a", False)]}, ["a"])


@pytest.mark.parametrize("seed", range(20))
def test_load_order_random_graphs_respect_dependencies(seed: int) -> None:
    rng = random.Random(seed)
    nodes = [f"t{i}" for i in range(rng.randint(2, 25))]
    edges: dict[str, list[FkEdge]] = {n: [] for n in nodes}
    for i, n in enumerate(nodes):
        for m in nodes[:i]:  # NOT NULL edges only point backwards: always acyclic
            if rng.random() < 0.3:
                edges[n].append(FkEdge(f"{m}_id", m, False))
        for m in nodes[i:]:  # nullable edges may point forwards and close cycles
            if rng.random() < 0.15:
                edges[n].append(FkEdge(f"{m}_nid", m, True))
    shuffled = nodes[:]
    rng.shuffle(shuffled)
    order, deferred = load_order(edges, shuffled)
    assert len(order) == len(nodes)
    position = {t: i for i, t in enumerate(order)}
    skipped = set(deferred)
    for child, fks in edges.items():
        for fk in fks:
            if (child, fk.column) in skipped:
                assert fk.nullable
            else:
                assert position[fk.parent] < position[child]


# --- generated reference ---------------------------------------------------------------


def _script() -> object:
    path = BACKEND / "scripts" / "generate_portability_coverage.py"
    spec = importlib.util.spec_from_file_location("generate_portability_coverage", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_committed_coverage_doc_matches_generator() -> None:
    assert COVERAGE_DOC.read_text(encoding="utf-8") == render_coverage()


def test_coverage_doc_content() -> None:
    text = render_coverage()
    assert "| `documents` | tenant | export |" in text
    assert "`chat_message_id` -> `chat_messages`; `chat_session_id` -> `chat_sessions`" in text
    assert "`allowed_user_ids`: json_refs (`$[*]` -> `users`)" in text
    assert chr(0x2014) not in text


def test_generator_script_write_and_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _script()
    out = tmp_path / "cov.md"
    assert module.main(["--check", "--out", str(out)]) == 1  # type: ignore[attr-defined]
    assert "stale" in capsys.readouterr().err
    assert module.main(["--out", str(out)]) == 0  # type: ignore[attr-defined]
    assert out.read_text(encoding="utf-8") == render_coverage()
    assert module.main(["--check", "--out", str(out)]) == 0  # type: ignore[attr-defined]
    out.write_text("old", encoding="utf-8")
    assert module.main(["--check", "--out", str(out)]) == 1  # type: ignore[attr-defined]
