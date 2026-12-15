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
    ColumnRule,
    Policy,
    RuleKind,
    Scope,
    exported_tables,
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


def _fk_edges() -> dict[str, set[str]]:
    return {
        name: {fk.column.table.name for c in t.columns for fk in c.foreign_keys}
        for name, t in _tables().items()
    }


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
            if looks_secret(column.name) and entry.rule_for(column.name).kind not in SECRET_KINDS:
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
    from app.domains.portability.registry import NON_SECRET_COLUMNS

    present = {c.name for t in _tables().values() for c in t.columns}
    assert NON_SECRET_COLUMNS <= present
    for entry in iter_entries():
        for name, rule in entry.columns.items():
            if name in NON_SECRET_COLUMNS:
                assert rule.kind not in SECRET_KINDS, f"{entry.table}.{name}"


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
        assert "organization_id" not in tables[entry.table].c, entry.table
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
    assert looks_secret("token_hash")
    assert looks_secret("hashed_password")
    assert not looks_secret("token_count")
    assert not looks_secret("title")


def test_load_order_for_real_metadata_reports_cycles() -> None:
    edges = _fk_edges()
    order, back = load_order(edges)
    assert sorted(order) == sorted(exported_tables())
    position = {t: i for i, t in enumerate(order)}
    back_set = set(back)
    exported = set(order)
    for child, parents in edges.items():
        for parent in parents & exported:
            if child in exported and (child, parent) not in back_set and parent != child:
                assert position[parent] < position[child], (child, parent)
    assert ("documents", "documents") in back_set  # self reference reported


def test_load_order_small_graphs() -> None:
    order, back = load_order({"b": ["a"], "c": ["b"], "a": []}, ["c", "b", "a"])
    assert order == ["a", "b", "c"]
    assert back == []
    order, back = load_order({"a": ["b"], "b": ["a"], "c": ["c"]}, ["a", "b", "c"])
    assert sorted(order) == ["a", "b", "c"]
    assert back == [("b", "a"), ("c", "c")]
    # edges to tables outside the selection are ignored
    assert load_order({"a": ["zzz"]}, ["a"]) == (["a"], [])


@pytest.mark.parametrize("seed", range(20))
def test_load_order_random_dags_respect_dependencies(seed: int) -> None:
    rng = random.Random(seed)
    nodes = [f"t{i}" for i in range(rng.randint(2, 25))]
    edges = {n: [m for m in nodes[:i] if rng.random() < 0.3] for i, n in enumerate(nodes)}
    shuffled = nodes[:]
    rng.shuffle(shuffled)
    order, back = load_order(edges, shuffled)
    assert back == []
    position = {t: i for i, t in enumerate(order)}
    assert len(order) == len(nodes)
    for child, parents in edges.items():
        for parent in parents:
            assert position[parent] < position[child]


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
