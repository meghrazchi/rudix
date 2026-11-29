#!/usr/bin/env python3
"""Render the generated table reference in ``docs/06_DATABASE_SCHEMA.md`` (1.0.0, R10-06).

Usage:
    python scripts/export_schema_doc.py                # rewrite the generated block
    python scripts/export_schema_doc.py --check        # exit 1 if the committed block differs
    python scripts/export_schema_doc.py --doc PATH     # another target (tests)

The block between ``<!-- generated:schema:start -->`` and ``<!-- generated:schema:end -->``
has one section per table of ``app.models`` ``Base.metadata`` (columns, keys, indexes,
constraints) and the row-level security class from ``app/db/rls.py``. Nothing outside the
markers is touched. No database is used: the models are imported and the Alembic script
directory is read for the head revision.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
BACKEND = SCRIPTS.parent
REPO = BACKEND.parent
DEFAULT_DOC = REPO / "docs" / "06_DATABASE_SCHEMA.md"
START_MARKER = "<!-- generated:schema:start -->"
END_MARKER = "<!-- generated:schema:end -->"
REGENERATE_HINT = "Regenerate it: cd backend && .venv/bin/python scripts/export_schema_doc.py"

BlockLoader = Callable[[], str]


def _export_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "rudix_export_openapi_for_schema_doc", SCRIPTS / "export_openapi.py"
    )
    if spec is None or spec.loader is None:  # pragma: no cover - the file ships with the repo
        raise ImportError("scripts/export_openapi.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _cell(value: object) -> str:
    """One Markdown table cell: single line, pipes escaped."""
    text = " ".join(str(value).split())
    return text.replace("|", "\\|")


def _code(value: object) -> str:
    text = " ".join(str(value).split())
    return f"`{text}`" if "`" not in text else text.replace("|", "\\|")


def rls_classes() -> dict[str, str]:
    """Table name to RLS class from the ``app.db.rls`` tuples."""
    from app.db import rls

    classes: dict[str, str] = {}
    for label, tables in (
        ("strict", rls.RLS_STRICT_TABLES),
        ("lookup", rls.RLS_LOOKUP_TABLES),
        ("identity", rls.RLS_IDENTITY_TABLES),
        ("pending", rls.RLS_PENDING_TABLES),
    ):
        for name in tables:
            classes[name] = label
    return classes


def _type_text(column: Any) -> str:
    from sqlalchemy.dialects import postgresql

    try:
        return str(column.type.compile(dialect=postgresql.dialect()))
    except Exception:  # pragma: no cover - a type without a PostgreSQL rendering
        return str(column.type)


def _default_text(column: Any) -> str:
    kinds = []
    if column.default is not None:
        kinds.append("app")
    if column.server_default is not None:
        kinds.append("db")
    return "+".join(kinds) if kinds else "no"


def _column_names(columns: Sequence[Any]) -> str:
    return ", ".join(str(column.name) for column in columns)


def _foreign_keys(table: Any) -> list[str]:
    rows = []
    for constraint in table.foreign_key_constraints:
        targets = ", ".join(
            f"{element.column.table.name}.{element.column.name}" for element in constraint.elements
        )
        local = _column_names(list(constraint.columns))
        on_delete = f" ON DELETE {constraint.ondelete}" if constraint.ondelete else ""
        rows.append(f"({local}) -> {targets}{on_delete}")
    return sorted(rows)


def _unique_constraints(table: Any) -> list[str]:
    from sqlalchemy import UniqueConstraint

    rows = []
    for constraint in table.constraints:
        if isinstance(constraint, UniqueConstraint):
            name = f"{constraint.name}: " if constraint.name else ""
            rows.append(f"{name}({_column_names(list(constraint.columns))})")
    return sorted(rows)


def _check_constraints(table: Any) -> list[str]:
    from sqlalchemy import CheckConstraint

    rows = []
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint):
            name = f"{constraint.name}: " if constraint.name else ""
            rows.append(f"{name}{' '.join(str(constraint.sqltext).split())}")
    return sorted(rows)


def _indexes(table: Any) -> list[str]:
    rows = []
    for index in table.indexes:
        parts = []
        for expression in index.expressions:
            name = getattr(expression, "name", None)
            parts.append(str(name) if name else " ".join(str(expression).split()))
        unique = "unique " if index.unique else ""
        rows.append(f"{index.name}: {unique}({', '.join(parts)})")
    return sorted(rows)


def render_table(table: Any, rls_class: str) -> str:
    """One Markdown section for a table."""
    tenant = "organization_id" in table.c
    lines = [
        f"### `{table.name}`",
        "",
        f"RLS class: `{rls_class}`; organization column: {'yes' if tenant else 'no'}.",
        "",
        "| Column | Type | Null | Default | PK |",
        "|---|---|---|---|---|",
    ]
    for column in table.columns:
        lines.append(
            f"| `{column.name}` | {_cell(_type_text(column))} "
            f"| {'yes' if column.nullable else 'no'} "
            f"| {_default_text(column)} | {'yes' if column.primary_key else ''} |"
        )
    lines.append("")
    primary = _column_names(list(table.primary_key.columns))
    lines.append(f"- Primary key: ({primary})" if primary else "- Primary key: none")
    for label, rows in (
        ("Foreign keys", _foreign_keys(table)),
        ("Unique constraints", _unique_constraints(table)),
        ("Check constraints", _check_constraints(table)),
        ("Indexes", _indexes(table)),
    ):
        if rows:
            lines.append(f"- {label}:")
            lines.extend(f"  - {_code(row)}" for row in rows)
    lines.append("")
    return "\n".join(lines)


def alembic_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config()
    config.set_main_option("script_location", str(BACKEND / "alembic"))
    heads = ScriptDirectory.from_config(config).get_heads()
    return ", ".join(sorted(heads))


def render_block() -> str:
    """The generated text between the markers (markers excluded)."""
    import app.models  # noqa: F401  (registers every model on Base.metadata)
    from app.db.base import Base

    classes = rls_classes()
    tables = sorted(Base.metadata.tables.values(), key=lambda table: table.name)
    counts: dict[str, int] = {}
    sections = []
    for table in tables:
        label = classes.get(table.name, "none")
        counts[label] = counts.get(label, 0) + 1
        sections.append(render_table(table, label))
    summary = ", ".join(f"{counts[label]} {label}" for label in sorted(counts))
    header = [
        "<!-- Generated by backend/scripts/export_schema_doc.py; do not edit by hand. -->",
        "",
        f"Alembic head: `{alembic_head()}`. {len(tables)} tables ({summary}).",
        "",
        "Columns: `Default` is `app` for a Python-side default, `db` for a server default.",
        "RLS class: `strict`, `lookup` and `identity` are the lists in `app/db/rls.py`;",
        "`pending` has a tenant column and no policy yet (`RLS_PENDING_TABLES`);",
        "`none` has no `organization_id` column and no policy: a child reached through a",
        "tenant-scoped parent, a per-user table, or a global table such as `organizations`.",
        "The reference is read from the models; an index or constraint created only in a",
        "migration is not listed (the hand-written sections name those).",
        "Partitioning is not listed per table: `app/db/partitioning.py` acts on tables found in",
        "`pg_partitioned_table` and no application table is registered as partitioned.",
        "",
    ]
    return "\n".join(header + sections)


def splice(document: str, block: str) -> str:
    """Replace the text between the markers; raises ValueError when they are missing."""
    start = document.find(START_MARKER)
    end = document.find(END_MARKER)
    if start < 0 or end < 0 or end < start:
        raise ValueError(f"{START_MARKER} and {END_MARKER} must both be present, in order")
    head = document[: start + len(START_MARKER)]
    tail = document[end:]
    return f"{head}\n\n{block.rstrip()}\n\n{tail}"


def load_block() -> str:
    """Render the block from the live models, imported with the export environment."""
    export = _export_module()
    export.prepare_environment()
    if str(BACKEND) not in sys.path:  # pragma: no cover - set when run from backend/
        sys.path.insert(0, str(BACKEND))
    with contextlib.redirect_stdout(sys.stderr):
        return render_block()


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write or check the schema block of docs/06.")
    parser.add_argument("--doc", type=Path, default=DEFAULT_DOC)
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the committed block differs"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, loader: BlockLoader = load_block) -> int:
    args = _parse_args(argv)
    target: Path = args.doc
    current = target.read_text(encoding="utf-8")
    try:
        rendered = splice(current, loader())
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if args.check:
        if current == rendered:
            print(f"{target} is up to date.")
            return 0
        print(f"{target} differs from the models.", file=sys.stderr)
        print(REGENERATE_HINT, file=sys.stderr)
        return 1
    target.write_text(rendered, encoding="utf-8")
    print(f"Schema block written to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
