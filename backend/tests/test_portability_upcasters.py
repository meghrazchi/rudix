"""Upcaster registry, row normalization, and the migration coverage gate (R17-06)."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from app.db.base import Base
from app.domains.portability import upcasters
from app.domains.portability.registry import exported_tables, get_entry
from app.domains.portability.services.import_.compat import (
    BACKEND_DIR,
    check_head,
    load_target_schema,
    minor_is_newer,
)
from app.domains.portability.services.import_.rows import TableNormalizer, UnknownRevision
from app.domains.portability.upcasters import (
    BASELINE_REVISION,
    UPCASTERS,
    no_change,
    steps_for,
    upcast_row,
    upcaster,
)

TABLE_ARG_POSITIONS = {
    "add_column": (0,),
    "drop_column": (0,),
    "alter_column": (0,),
    "batch_alter_table": (0,),
    "create_index": (1,),
    "drop_index": (1,),
    "create_check_constraint": (1,),
    "create_unique_constraint": (1,),
    "create_foreign_key": (1,),
    "drop_constraint": (1,),
    "rename_table": (0, 1),
}
TABLE_KEYWORDS = ("table_name", "source_table", "table")
SQL_TABLE = re.compile(
    r"(?:ALTER\s+TABLE|UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+(?:ONLY\s+)?\"?([a-z_][a-z0-9_]*)",
    re.IGNORECASE,
)


def _constants(tree: ast.Module) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            found[node.targets[0].id] = node.value.value
    return found


def _text(node: ast.AST, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.JoinedStr):  # f"ALTER TABLE {ORGS} ..." with known constants
        parts = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                parts.append(str(part.value))
            elif isinstance(part, ast.FormattedValue):
                parts.append(_text(part.value, names) or "?")
        return "".join(parts)
    return None


def tables_touched(source: str) -> set[str]:
    """Table names a migration alters (not creates or drops): op calls and raw ALTER/UPDATE SQL."""
    tree = ast.parse(source)
    names = _constants(tree)
    touched: set[str] = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        method = node.func.attr
        if method in TABLE_ARG_POSITIONS:
            for index in TABLE_ARG_POSITIONS[method]:
                if index < len(node.args) and (text := _text(node.args[index], names)):
                    touched.add(text)
            for keyword in node.keywords:
                if keyword.arg in TABLE_KEYWORDS and (text := _text(keyword.value, names)):
                    touched.add(text)
        elif method == "execute" and node.args and (sql := _text(node.args[0], names)):
            touched.update(m.group(1).lower() for m in SQL_TABLE.finditer(sql))
    return touched


def _revisions_after_baseline() -> list[tuple[str, Path]]:
    versions = BACKEND_DIR / "alembic" / "versions"
    by_revision: dict[str, Path] = {}
    for path in versions.glob("*.py"):
        match = re.search(r'^revision: str = "([^"]+)"', path.read_text(), re.MULTILINE)
        if match:
            by_revision[match.group(1)] = path
    chain = load_target_schema().chain
    after = chain[chain.index(BASELINE_REVISION) + 1 :]
    return [(rev, by_revision[rev]) for rev in after]


def test_every_migration_touching_an_exported_table_has_an_upcaster() -> None:
    exported = set(exported_tables())
    missing = []
    for revision, path in _revisions_after_baseline():
        for table in sorted(tables_touched(path.read_text()) & exported):
            if table not in UPCASTERS.get(revision, {}):
                missing.append((revision, table))
    assert missing == [], (
        "a migration that alters an exported table needs an upcaster or no_change marker "
        f"in app/domains/portability/upcasters.py: {missing}"
    )


def test_registered_upcasters_point_at_real_revisions_and_exported_tables() -> None:
    chain = load_target_schema().chain
    exported = set(exported_tables())
    for revision, tables in UPCASTERS.items():
        assert revision in chain and chain.index(revision) > chain.index(BASELINE_REVISION)
        assert set(tables) <= exported


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('op.add_column("documents", sa.Column("x", sa.Integer()))', {"documents"}),
        ('op.create_index("ix", "chat_sessions", ["a"])', {"chat_sessions"}),
        ('op.drop_index("ix", table_name="citations")', {"citations"}),
        ('with op.batch_alter_table("users") as b:\n    b.add_column(c)', {"users"}),
        ('T = "documents"\nop.alter_column(T, "x", nullable=True)', {"documents"}),
        ('op.execute("ALTER TABLE collections ADD COLUMN y int")', {"collections"}),
        ('T = "documents"\nop.execute(f"UPDATE {T} SET a = 1")', {"documents"}),
        ('op.create_table("brand_new", sa.Column("id", sa.Uuid()))', set()),
        ('op.create_foreign_key("fk", "documents", "users", ["u"], ["id"])', {"documents"}),
        ("op.execute(some_call())", set()),
    ],
)
def test_migration_scanner_finds_altered_tables(source: str, expected: set[str]) -> None:
    assert tables_touched(source) == expected


def test_scanner_would_flag_an_unregistered_alteration() -> None:
    source = 'op.add_column("documents", sa.Column("language_code", sa.String(8)))'
    assert tables_touched(source) & set(exported_tables()) == {"documents"}


# ----- registry mechanics -----------------------------------------------------------------


def test_registration_rules(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(upcasters, "UPCASTERS", {})
    with pytest.raises(ValueError, match="note"):
        no_change("r9", "documents", " ")
    no_change("r9", "documents", "new nullable column")
    with pytest.raises(ValueError, match="duplicate"):
        no_change("r9", "documents", "again")

    @upcaster("r9", "citations")
    def _fn(row: dict[str, Any]) -> dict[str, Any]:
        return row

    assert upcasters.UPCASTERS["r9"]["citations"].fn is _fn


def test_steps_follow_migration_order_and_skip_markers() -> None:
    def add_a(row: dict[str, Any]) -> dict[str, Any]:
        row["a"] = 1
        return row

    def double_a(row: dict[str, Any]) -> dict[str, Any]:
        row["a"] *= 2
        return row

    registry = {
        "r2": {"documents": upcasters.Upcaster(add_a)},
        "r3": {"documents": upcasters.Upcaster(None, "no change")},
        "r4": {"documents": upcasters.Upcaster(double_a), "citations": upcasters.Upcaster(add_a)},
    }
    chain = ["r1", "r2", "r3", "r4"]
    steps = steps_for("documents", "r1", chain, registry)
    assert upcast_row({}, steps) == {"a": 2}
    assert steps_for("documents", "r2", chain, registry) == [double_a]
    assert steps_for("documents", "r4", chain, registry) == []
    with pytest.raises(ValueError):
        steps_for("documents", "zzz", chain, registry)


def test_normalizer_applies_upcasters_skips_unknown_and_defaults_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table = Base.metadata.tables["collections"]
    entry = get_entry("collections")

    def rename(row: dict[str, Any]) -> dict[str, Any]:
        row["name"] = row.pop("title")
        return row

    monkeypatch.setitem(UPCASTERS, "r_next", {"collections": upcasters.Upcaster(rename)})
    chain = [BASELINE_REVISION, "r_next"]
    norm = TableNormalizer.build(table, entry, BASELINE_REVISION, chain)
    assert norm.upcast
    row = norm.normalize({"id": "6f1a7c2e-0000-4000-8000-000000000001", "title": "T", "future": 1})
    assert row["name"] == "T" and "future" not in row
    assert norm.unknown_columns == {"future"}
    assert norm.missing_columns
    assert "id" not in norm.required_missing
    with pytest.raises(UnknownRevision):
        TableNormalizer.build(table, entry, "nope", chain)
    current = TableNormalizer.build(table, entry, "r_next", chain)
    assert not current.upcast


# ----- compat -----------------------------------------------------------------------------


def test_head_check_names_the_minimum_version_and_is_safe() -> None:
    schema = load_target_schema()
    assert check_head(schema.head, "1.7.0", schema) is None
    issue = check_head("29991231_9999", "9.9.0", schema)
    assert issue is not None and issue.code == "archive_newer_than_target"
    assert "9.9.0" in issue.message and "29991231_9999" in issue.message
    hostile = check_head("<script>", "x y\n", schema)
    assert hostile is not None and "script" not in hostile.message and "unknown" in hostile.message


def test_minor_version_comparison() -> None:
    assert not minor_is_newer("2.0")
    assert minor_is_newer("2.4")
