"""Column plan of one exported table: kinds from the ORM, rules from the registry (R17-04).

Rules (see ``registry.model.RuleKind``):

- ``drop`` and ``reissue``: the column is omitted from every row. The importer generates a
  fresh value for ``reissue`` columns and rebuilds derived ``drop`` columns itself.
- ``redact``: the value is replaced by a fixed placeholder (the column is NOT NULL).
- ``target_org``: exported as null (the importer sets the new organization).
- ``export``, ``remap_user``, ``object_ref``, ``json_refs``: kept as read;
  the importer rewrites them (R17-07, R17-08). It never trusts an organization id from here.

A column that looks secret by name but carries no rule is omitted as well (defence in depth;
the registry test already refuses such a registry).
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any, Final

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    Numeric,
    SmallInteger,
    String,
    Table,
    Time,
    Uuid,
)
from sqlalchemy import Enum as SAEnum

from app.domains.portability.archive.encoding import ValueKind
from app.domains.portability.archive.manifest import ReportExclusion
from app.domains.portability.registry import RuleKind, TableEntry, looks_secret

REDACTED: Final[str] = "[redacted]"
_KIND_BY_TYPE: Final[tuple[tuple[type, ValueKind], ...]] = (
    (Boolean, "bool"),
    (Uuid, "uuid"),
    (DateTime, "datetime"),
    (Date, "date"),
    (Time, "time"),
    (Numeric, "decimal"),  # Float is a Numeric subclass, so Float is listed first below
    (LargeBinary, "bytes"),
    (JSON, "json"),
)
_INT_TYPES: Final[tuple[type, ...]] = (Integer, BigInteger, SmallInteger)
_OMITTED: Final[frozenset[RuleKind]] = frozenset({RuleKind.DROP, RuleKind.REISSUE})


def column_kind(column: Column[Any]) -> ValueKind:
    """The archive value kind of an ORM column (shared with the importer)."""
    ctype = column.type
    if isinstance(ctype, Float):
        return "float"
    if isinstance(ctype, _INT_TYPES):
        return "int"
    for sa_type, kind in _KIND_BY_TYPE:
        if isinstance(ctype, sa_type):
            return kind
    # TSVECTOR, ARRAY, and anything else: JSON-native passthrough (or dropped by a rule).
    return "str" if isinstance(ctype, String | SAEnum) else "json"


@dataclass(frozen=True, slots=True)
class ColumnPlan:
    table: str
    names: tuple[str, ...]  # exported columns, in table order
    kinds: Mapping[str, ValueKind]
    redacted: Mapping[str, Any]  # column -> placeholder
    omitted: Mapping[str, str]  # column -> reason (never exported)
    nulled: frozenset[str] = frozenset()  # exported as null (the importer sets the new org)

    def shape(self, row: Mapping[str, Any]) -> dict[str, Any]:
        """The exported form of a database row (placeholders applied, omitted keys gone)."""
        out = {name: row[name] for name in self.names}
        out.update(dict.fromkeys(self.nulled))
        out.update(self.redacted)
        return out

    def exclusions(self) -> Iterator[ReportExclusion]:
        for column, reason in sorted(self.omitted.items()):
            yield ReportExclusion(table=self.table, column=column, reason=reason[:512])
        for column in sorted(self.redacted):
            yield ReportExclusion(
                table=self.table, column=column, reason="replaced by a placeholder"
            )


def _placeholder(column: Column[Any]) -> Any:
    kind = column_kind(column)
    if kind == "json":
        return {}
    if kind == "str":
        length = getattr(column.type, "length", None)
        return REDACTED if not length or length >= len(REDACTED) else REDACTED[:length]
    return None  # pragma: no cover - the registry only redacts text and JSON columns


def build_plan(table: Table, entry: TableEntry) -> ColumnPlan:
    names: list[str] = []
    kinds: dict[str, ValueKind] = {}
    redacted: dict[str, Any] = {}
    omitted: dict[str, str] = {}
    nulled: set[str] = set()
    for column in table.columns:
        rule = entry.rule_for(column.name)
        if rule.kind in _OMITTED:
            omitted[column.name] = rule.reason or rule.kind.value
        elif rule.kind is RuleKind.REDACT:
            redacted[column.name] = _placeholder(column)
            kinds[column.name] = column_kind(column)
        elif rule.kind is RuleKind.TARGET_ORG:
            # The source organization id (a multi-org user's home org may be another tenant's)
            # is never exported; the importer sets the new organization.
            nulled.add(column.name)
            names.append(column.name)
            kinds[column.name] = column_kind(column)
        elif rule.kind is RuleKind.EXPORT and looks_secret(entry.table, column.name):
            omitted[column.name] = "secret-looking column without a review, omitted"
        else:
            names.append(column.name)
            kinds[column.name] = column_kind(column)
    return ColumnPlan(
        table=entry.table,
        names=tuple(names),
        kinds=kinds,
        redacted=redacted,
        omitted=omitted,
        nulled=frozenset(nulled),
    )
