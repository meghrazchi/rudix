"""Content types and locales: how to read the fields of an entry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.contentful.client import ContentfulClient
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

_PAGE = 1000
_MAX_PAGES = 5


@dataclass(frozen=True)
class ContentType:
    id: str
    name: str
    display_field: str
    # (field id, field name) in the order of the content model.
    fields: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Schema:
    types: Mapping[str, ContentType]
    # The default locale first, the others by code.
    locales: tuple[str, ...]

    def digest(self) -> str:
        """Changes when a type, a field name, or a locale does."""
        types = [
            [kind.id, kind.name, kind.display_field, kind.fields]
            for _, kind in sorted(self.types.items())
        ]
        return hash_dict([types, self.locales])[:16]


def dicts(value: object, what: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ConnectorProviderUnavailableError(f"Contentful sent no list of {what}.")
    return [entry for entry in value if isinstance(entry, dict)]


def ident(value: object) -> str:
    """``sys.id`` of a resource or link; empty when there is none."""
    system = value.get("sys") if isinstance(value, dict) else None
    found = system.get("id") if isinstance(system, dict) else None
    return found if isinstance(found, str) else ""


def one_line(value: object) -> str:
    return " ".join(storable(value).split()) if isinstance(value, str) else ""


def storable(text: str) -> str:
    """Without zero characters and half emoji, which no database or file takes."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode()


async def read_types(client: ContentfulClient) -> dict[str, ContentType]:
    types: dict[str, ContentType] = {}
    for number in range(_MAX_PAGES):
        query = {"limit": str(_PAGE), "skip": str(number * _PAGE), "order": "sys.createdAt"}
        answer = await client.get("content_types", query)
        rows = dicts(answer.get("items"), "content types")
        for row in rows:
            key = ident(row)
            if not key:
                continue
            fields = row.get("fields")
            types[key] = ContentType(
                id=key,
                name=one_line(row.get("name")) or key,
                display_field=str(row.get("displayField") or ""),
                fields=tuple(
                    (field["id"], one_line(field.get("name")) or field["id"])
                    for field in (fields if isinstance(fields, list) else [])
                    if isinstance(field, dict) and isinstance(field.get("id"), str)
                ),
            )
        if len(rows) < _PAGE:
            return types
    raise ConnectorProviderUnavailableError("Contentful has more content types than expected.")


async def read_schema(client: ContentfulClient) -> Schema:
    answer = await client.get("locales")
    rows = [row for row in dicts(answer.get("items"), "locales") if row.get("code")]
    rows.sort(key=lambda row: (row.get("default") is not True, str(row["code"])))
    return Schema(await read_types(client), tuple(str(row["code"]) for row in rows))
