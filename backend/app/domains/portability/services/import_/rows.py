"""Reading one table of an archive: upcast, drop unknown columns, decode (R17-06).

A row is upcast in its encoded (JSON) form through the registered upcasters, newer-minor
columns that this build does not know are dropped and listed, absent columns are noted (the
importer leaves them out so the model default applies), and known columns are decoded with
the stable value kinds. The result never holds an ``organization_id`` the importer may trust:
the apply step always overwrites it.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Integer, Table

from app.domains.portability.archive.encoding import decode_row
from app.domains.portability.registry import TableEntry
from app.domains.portability.services.export.columns import ColumnPlan, build_plan
from app.domains.portability.upcasters import RowFn, steps_for, upcast_row


class UnknownRevision(Exception):
    """The table file was written at a revision this build does not know."""


@dataclass(slots=True)
class TableNormalizer:
    table: Table
    entry: TableEntry
    plan: ColumnPlan
    steps: list[RowFn]
    written_revision: str
    unknown_columns: set[str] = field(default_factory=set)
    missing_columns: set[str] = field(default_factory=set)
    required_missing: set[str] = field(default_factory=set)
    _expected: frozenset[str] = frozenset()
    _known: frozenset[str] = frozenset()

    @classmethod
    def build(
        cls,
        table: Table,
        entry: TableEntry,
        written_revision: str,
        chain: Sequence[str],
    ) -> TableNormalizer:
        try:
            steps = steps_for(table.name, written_revision, chain)
        except ValueError as exc:
            raise UnknownRevision from exc
        plan = build_plan(table, entry)
        normalizer = cls(table, entry, plan, steps, written_revision)
        normalizer._expected = frozenset(plan.names) | frozenset(plan.redacted)
        normalizer._known = normalizer._expected | frozenset(plan.omitted)
        return normalizer

    @property
    def upcast(self) -> bool:
        return bool(self.steps)

    def normalize(self, raw: dict[str, Any]) -> dict[str, Any]:
        row = upcast_row(raw, self.steps)
        for name in row.keys() - self._known:
            self.unknown_columns.add(name)
        # Columns the exporter omits on purpose are not accepted back from an archive.
        known = {k: v for k, v in row.items() if k in self._expected}
        missing = self._expected - known.keys()
        if missing:
            self.missing_columns |= missing
            self.required_missing |= {n for n in missing if _is_required(self.table, n)}
        return decode_row(known, self.plan.kinds)

    def normalize_all(self, rows: Iterable[dict[str, Any]]) -> Iterator[dict[str, Any]]:
        for raw in rows:
            yield self.normalize(raw)


def _is_required(table: Table, name: str) -> bool:
    """A NOT NULL column without any default: an archive missing it cannot be imported."""
    column = table.columns[name]
    if column.primary_key and isinstance(column.type, Integer):
        return False  # database generated
    return not column.nullable and column.default is None and column.server_default is None
