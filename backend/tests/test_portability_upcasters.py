"""Upcaster registry, row normalization, and the migration coverage gate (R17-06)."""

from __future__ import annotations

import ast
import json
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
_IDENT = r"(?:\"?[a-z_][a-z0-9_]*\"?\.)?\"?([a-z_][a-z0-9_]*)"
SQL_TABLE = re.compile(
    r"(?:ALTER\s+TABLE(?:\s+IF\s+EXISTS)?|UPDATE|INSERT\s+INTO|DELETE\s+FROM"
    r"|CREATE\s+(?:UNIQUE\s+)?INDEX(?:\s+CONCURRENTLY)?(?:\s+IF\s+NOT\s+EXISTS)?\s+\S+\s+ON)"
    rf"\s+(?:ONLY\s+)?{_IDENT}",
    re.IGNORECASE,
)
SQL_UNRESOLVED = re.compile(
    r"(?:ALTER\s+TABLE(?:\s+IF\s+EXISTS)?|UPDATE|INSERT\s+INTO|DELETE\s+FROM)\s+(?:ONLY\s+)?\?"
)
# revision -> reasons a scan result may stay unresolved (a dynamic table name was reviewed by hand)
UNRESOLVED_ALLOWLIST: dict[str, str] = {
    "20261216_0001": "FK helper takes the table as a parameter; only evaluation_runs and "
    "evaluation_results are passed (reviewed, both are registered as no_change)",
    "20261216_0003": "batch_alter_table(TABLE) calls on evaluation_questions only (reviewed, "
    "registered as no_change)",
    "20261216_0004": "RLS statements from a literal list of the four new judge tables "
    "(reviewed; the exported two are registered as no_change)",
    "20261216_0005": "RLS statements of the one new table evaluation_reference_runs "
    "(reviewed, registered as no_change)",
    "20261216_0006": "RLS statements of the one new table evaluation_schedules "
    "(reviewed, not exported)",
    "20261216_0002": "dynamic parts are index and constraint names; the table is always "
    "evaluation_results (reviewed, registered as no_change)",
    "20261227_0004": "the dynamic statement only reads pg_index for the index name; the index is "
    "on external_items (reviewed, registered as no_change)",
    "20261228_0004": "RLS statements from a literal list of the eight new automation tables "
    "(reviewed; no archive is older than the exported one)",
    "20261228_0005": "one helper replaces CHECK lists of notifications, email_delivery_logs, "
    "user_notification_preferences and ai_activity_events (reviewed, exported ones registered)",
    "20261228_0010": "one helper replaces the event_type CHECK lists of email_delivery_logs and "
    "user_notification_preferences (reviewed, both are registered as no_change)",
    "20261228_0008": "the dynamic statement only reads pg_index for the index name; the index is "
    "on org_model_provider_change_log, which has its no_change step",
    "20261228_0009": "RLS statements of the one new table connector_account_links "
    "(reviewed, a member's own proof, not exported)",
    "20261228_0003": "the dynamic statement only reads pg_index for the index name; the index is "
    "on document_versions (reviewed, registered as no_change)",
    "20261227_0001": "one helper replaces the item_type check of external_items and "
    "external_item_tombstones (reviewed, both are registered as no_change)",
    "20261227_0002": "create helper and RLS statements for the four new source access tables "
    "(reviewed, not exported); connector_connections is registered as no_change",
    "20261228_0002": "RLS statements from a literal list of the two new relation tables "
    "(reviewed, derived data, not exported); document_references is registered as no_change",
}
SNAPSHOT = Path(__file__).parent / "fixtures" / "portability_schema_snapshot.json"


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
    if isinstance(node, ast.Call) and node.args:  # sa.text("...") / text("...")
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name == "text":
            return _text(node.args[0], names)
    if isinstance(node, ast.JoinedStr):  # f"ALTER TABLE {ORGS} ..." with known constants
        parts = []
        for part in node.values:
            if isinstance(part, ast.Constant):
                parts.append(str(part.value))
            elif isinstance(part, ast.FormattedValue):
                parts.append(_text(part.value, names) or "?")
        return "".join(parts)
    return None


def scan_migration(source: str) -> tuple[set[str], list[str]]:
    """``(tables altered, unresolved calls)``: op calls and raw ALTER/UPDATE/CREATE INDEX SQL.

    A call that names a table through something the scan cannot read (a loop variable, a
    function result) is reported as unresolved, which fails the gate unless allow-listed.
    """
    tree = ast.parse(source)
    names = _constants(tree)
    touched: set[str] = set()
    unresolved: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        method = node.func.attr
        if method in TABLE_ARG_POSITIONS:
            candidates = [node.args[i] for i in TABLE_ARG_POSITIONS[method] if i < len(node.args)]
            candidates += [k.value for k in node.keywords if k.arg in TABLE_KEYWORDS]
            for candidate in candidates:
                text = _text(candidate, names)
                if text:
                    touched.add(text)
                else:
                    unresolved.append(f"{method}:{node.lineno}")
        elif method == "execute" and node.args:
            sql = _text(node.args[0], names)
            if sql is None:
                if isinstance(node.args[0], ast.Name | ast.JoinedStr | ast.BinOp):
                    unresolved.append(f"execute:{node.lineno}")
                continue
            touched.update(m.group(1).lower() for m in SQL_TABLE.finditer(sql))
            if SQL_UNRESOLVED.search(sql):
                unresolved.append(f"execute:{node.lineno}")
    return touched, unresolved


def tables_touched(source: str) -> set[str]:
    return scan_migration(source)[0]


REVISION_LINE = re.compile(r"^revision\s*(?::\s*str)?\s*=\s*[\"']([^\"']+)[\"']", re.MULTILINE)


def migration_files(versions: Path) -> dict[str, Path]:
    by_revision: dict[str, Path] = {}
    for path in versions.glob("*.py"):
        match = REVISION_LINE.search(path.read_text())
        if match:
            by_revision[match.group(1)] = path
    return by_revision


def revisions_after_baseline(chain: tuple[str, ...], versions: Path) -> list[tuple[str, Path]]:
    by_revision = migration_files(versions)
    result = []
    for revision in chain[chain.index(BASELINE_REVISION) + 1 :]:
        if revision not in by_revision:
            pytest.fail(f"no migration file declares revision {revision}: fix the scan pattern")
        result.append((revision, by_revision[revision]))
    return result


def _revisions_after_baseline() -> list[tuple[str, Path]]:
    return revisions_after_baseline(
        load_target_schema().chain, BACKEND_DIR / "alembic" / "versions"
    )


def test_every_migration_touching_an_exported_table_has_an_upcaster() -> None:
    exported = set(exported_tables())
    missing = []
    unresolved = []
    for revision, path in _revisions_after_baseline():
        touched, dynamic = scan_migration(path.read_text())
        if dynamic and revision not in UNRESOLVED_ALLOWLIST:
            unresolved.append((revision, dynamic))
        for table in sorted(touched & exported):
            if table not in UPCASTERS.get(revision, {}):
                missing.append((revision, table))
    assert unresolved == [], (
        "a migration names a table the scan cannot read; use a literal name or list the "
        f"revision in UNRESOLVED_ALLOWLIST after a manual review: {unresolved}"
    )
    assert missing == [], (
        "a migration that alters an exported table needs an upcaster or no_change marker "
        f"in app/domains/portability/upcasters.py: {missing}"
    )


def current_columns() -> dict[str, list[str]]:
    return {
        name: sorted(c.name for c in Base.metadata.tables[name].columns)
        for name in sorted(exported_tables())
        if name in Base.metadata.tables
    }


def schema_drift(
    snapshot: dict[str, list[str]], current: dict[str, list[str]], registered: set[str]
) -> list[str]:
    """Exported tables whose columns differ from the baseline without any registration."""
    drift = []
    for name in sorted(set(snapshot) | set(current)):
        if name not in snapshot:
            continue  # a new table has no older archives to upcast
        if snapshot[name] != current.get(name) and name not in registered:
            drift.append(name)
    return drift


def test_exported_schema_matches_the_baseline_snapshot_or_is_registered() -> None:
    snapshot = json.loads(SNAPSHOT.read_text())
    assert snapshot["revision"] == BASELINE_REVISION, "regenerate the snapshot with the baseline"
    chain = load_target_schema().chain
    registered = {
        table
        for revision, tables in UPCASTERS.items()
        if revision in chain[chain.index(BASELINE_REVISION) + 1 :]
        for table in tables
    }
    drift = schema_drift(snapshot["tables"], current_columns(), registered)
    assert drift == [], (
        "an exported table changed since the baseline schema without an upcaster or "
        f"no_change registration in app/domains/portability/upcasters.py: {drift}"
    )


def test_drift_detection_rules() -> None:
    snapshot = {"a": ["x"], "b": ["x"], "gone": ["x"]}
    current = {"a": ["x", "y"], "b": ["x"], "new": ["z"]}
    assert schema_drift(snapshot, current, set()) == ["a", "gone"]
    assert schema_drift(snapshot, current, {"a", "gone"}) == []


def test_missing_revision_file_fails_loudly(tmp_path: Path) -> None:
    (tmp_path / "x.py").write_text('revision = "r1"\n')
    (tmp_path / "y.py").write_text("# no revision\n")
    assert migration_files(tmp_path) == {"r1": tmp_path / "x.py"}
    chain = (BASELINE_REVISION, "r1", "r2")
    with pytest.raises(pytest.fail.Exception, match="r2"):
        revisions_after_baseline(chain, tmp_path)
    assert revisions_after_baseline(chain[:2], tmp_path) == [("r1", tmp_path / "x.py")]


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
        ('op.execute(sa.text("ALTER TABLE documents ADD COLUMN y int"))', {"documents"}),
        ('bind.execute(text("UPDATE citations SET a = 1"))', {"citations"}),
        ('op.execute("ALTER TABLE IF EXISTS ONLY public.users ADD COLUMN y int")', {"users"}),
        ('op.execute("CREATE INDEX ix_a ON chat_sessions (a)")', {"chat_sessions"}),
        (
            'op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_a ON \\"citations\\" (a)")',
            {"citations"},
        ),
    ],
)
def test_migration_scanner_finds_altered_tables(source: str, expected: set[str]) -> None:
    assert tables_touched(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "for t in TABLES:\n    op.add_column(t, c)",
        'op.alter_column(table_name=name(), column_name="x")',
        "op.execute(statement)",
        'op.execute(f"UPDATE {t} SET a = 1")',
        'op.execute("ALTER TABLE " + t)',
    ],
)
def test_dynamic_table_names_are_reported_as_unresolved(source: str) -> None:
    touched, unresolved = scan_migration(source)
    assert touched == set() and unresolved


def test_resolvable_names_are_not_unresolved() -> None:
    source = 'T = "documents"\nop.add_column(T, c)\nop.execute(f"UPDATE {T} SET a = 1")'
    assert scan_migration(source) == ({"documents"}, [])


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
    chain = schema.chain
    old = check_head(chain[chain.index(BASELINE_REVISION) - 1], "1.6.0", schema)
    assert old is not None and old.code == "archive_older_than_supported"
    assert check_head(BASELINE_REVISION, "1.7.0", schema) is None
    hostile = check_head("<script>", "x y\n", schema)
    assert hostile is not None and "script" not in hostile.message and "unknown" in hostile.message


def test_minor_version_comparison() -> None:
    assert not minor_is_newer("2.0")
    assert minor_is_newer("2.4")
