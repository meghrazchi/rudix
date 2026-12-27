"""Which fields of a table are read. Pure functions.

Left out: fields that change without anybody changing the record (current time, last change) or
that hold addresses that expire, because every sync would write such records again.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.airtable.config import TABLE_PATTERN
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

ATTACHMENTS = "multipleAttachments"
_SKIPPED = frozenset({ATTACHMENTS, "button", "lastModifiedBy", "lastModifiedTime"})
_CLOCK = re.compile(r"\b(?:NOW|TODAY)\s*\(", re.IGNORECASE)


@dataclass(frozen=True)
class Table:
    id: str
    name: str
    primary_id: str
    # (id, name), in an order that does not depend on the layout of the table.
    text_fields: tuple[tuple[str, str], ...]
    file_fields: tuple[str, ...]


@dataclass(frozen=True)
class Base:
    id: str
    name: str
    access: ItemAccess
    tables: tuple[Table, ...]

    def table(self, table_id: str) -> Table | None:
        return next((table for table in self.tables if table.id == table_id), None)


def dicts(value: Any, what: str) -> list[dict[str, Any]]:
    """A list the answer must have. Without it nothing may be concluded from the answer."""
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise ConnectorProviderUnavailableError(f"Airtable sent no list of {what}.")
    return value


def one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _options(field: Mapping[str, Any]) -> dict[str, Any]:
    options = field.get("options")
    return options if isinstance(options, dict) else {}


def _changes_by_itself(fields: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """Fields computed from the current time, directly or through other fields of the base."""
    found = {
        field_id
        for field_id, field in fields.items()
        if _CLOCK.search(str(_options(field).get("formula") or ""))
    }
    while True:
        more = {
            field_id
            for field_id, field in fields.items()
            if found
            & {
                *(_options(field).get("referencedFieldIds") or ()),
                _options(field).get("fieldIdInLinkedTable"),
            }
        }
        if more <= found:
            return found
        found |= more


def _has_text(field: Mapping[str, Any]) -> bool:
    options = _options(field)
    result = options.get("result")
    kinds = {field.get("type"), result.get("type") if isinstance(result, dict) else None}
    return not kinds & _SKIPPED and options.get("isValid") is not False


def read_tables(answer: Mapping[str, Any]) -> tuple[Table, ...]:
    """The tables of a base from its schema."""
    raw = [
        (table, {str(f.get("id")): f for f in dicts(table.get("fields"), "fields")})
        for table in dicts(answer.get("tables"), "tables")
    ]
    moving = _changes_by_itself({i: field for _, fields in raw for i, field in fields.items()})
    tables = []
    for table, fields in raw:
        table_id = str(table.get("id"))
        if re.fullmatch(TABLE_PATTERN, table_id) is None:
            raise ConnectorProviderUnavailableError("Airtable left out the id of a table.")
        texts = [
            (field_id, one_line(field.get("name")) or field_id)
            for field_id, field in fields.items()
            if field_id not in moving and _has_text(field)
        ]
        tables.append(
            Table(
                id=table_id,
                name=one_line(table.get("name")) or table_id,
                primary_id=str(table.get("primaryFieldId")),
                text_fields=tuple(sorted(texts, key=lambda entry: (entry[1], entry[0]))),
                file_fields=tuple(
                    sorted(i for i, f in fields.items() if f.get("type") == ATTACHMENTS)
                ),
            )
        )
    return tuple(sorted(tables, key=lambda table: table.id))
