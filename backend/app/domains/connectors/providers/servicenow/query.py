"""Encoded queries built from validated parts, and the same conditions checked on each row.

``^`` separates the parts of an encoded query and ``javascript:`` runs code, so a value that
is not a plain id, name, or time is refused. ServiceNow ignores a part it does not accept (a
typing error, or a column the account may not query) and then returns MORE rows; therefore
every condition is checked again on what came back.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.services.provider_adapter import ConnectorContentError

SYS_ID = re.compile(r"[0-9A-Za-z_-]{1,32}")
_FIELD = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?")
_VALUE = re.compile(r"[0-9A-Za-z_.-]{1,80}|\d{4}-\d\d-\d\d \d\d:\d\d:\d\d")
_TIME = "%Y-%m-%d %H:%M:%S"

Row = Mapping[str, Any]


def value_of(row: Row, field: str) -> str | None:
    """The stored value of a field; None when the answer does not hold the field."""
    raw = row.get(field)
    if isinstance(raw, Mapping):
        raw = raw.get("value")
    return raw if isinstance(raw, str) else None


def display_of(row: Row, field: str) -> str:
    """The text people see (``sysparm_display_value=all``), or the stored value."""
    raw = row.get(field)
    if isinstance(raw, Mapping):
        shown = raw.get("display_value")
        return shown if isinstance(shown, str) else ""
    return raw if isinstance(raw, str) else ""


def ids_of(value: str) -> tuple[str, ...]:
    """The entries of a list field (comma separated)."""
    return tuple(sorted({part.strip() for part in value.split(",") if part.strip()}))


def format_time(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(_TIME)


def parse_time(value: str) -> datetime:
    try:
        return datetime.strptime(value, _TIME).replace(tzinfo=UTC)
    except ValueError as exc:
        raise ConnectorContentError("ServiceNow returned a time that is not valid") from exc


@dataclass(frozen=True)
class Condition:
    field: str
    operator: str
    values: tuple[str, ...]

    def __post_init__(self) -> None:
        if _FIELD.fullmatch(self.field) is None or not self.values:
            raise ConnectorContentError("ServiceNow query field is not valid")
        if any(_VALUE.fullmatch(value) is None for value in self.values):
            raise ConnectorContentError("ServiceNow query value is not valid")

    def encode(self) -> str:
        return f"{self.field}{self.operator}{','.join(self.values)}"

    def accepts(self, row: Row) -> bool:
        value = value_of(row, self.field)
        if value is None:
            return False
        if self.operator in ("=", "IN"):
            return value in self.values
        limit = self.values[0]
        return value > limit if self.operator == ">" else value >= limit


def equals(field: str, value: str) -> Condition:
    return Condition(field, "=", (value,))


def one_of(field: str, values: Iterable[str]) -> Condition:
    return Condition(field, "IN", tuple(sorted(set(values))))


def after(field: str, value: str) -> Condition:
    return Condition(field, ">", (value,))


def at_least(field: str, value: str) -> Condition:
    return Condition(field, ">=", (value,))


def encode(conditions: Sequence[Condition], order: Sequence[str], *, descending: bool) -> str:
    word = "ORDERBYDESC" if descending else "ORDERBY"
    return "^".join([*(c.encode() for c in conditions), *(f"{word}{name}" for name in order)])
