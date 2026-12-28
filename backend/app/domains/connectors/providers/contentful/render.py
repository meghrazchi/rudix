"""Entry fields, rich text, and Markdown to readable text. Pure functions."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.contentful.schema import Schema, ident, one_line, storable
from app.domains.connectors.sdk.transcript import render_document

MAX_TEXT_CHARS = 1_000_000
_MAX_NESTING = 40
# Bounded repeats: a text full of "![" must not make this slow.
_IMAGE = re.compile(r"!\[([^\[\]\n]{0,500})\]\([^()\s]{0,2000}\)")
_HEADINGS = {f"heading-{level}": "#" * level for level in range(1, 7)}
ALL_LOCALES = "*"

Links = list[tuple[str, str]]


@dataclass(frozen=True)
class Source:
    """What is needed to read entries: the content model and the chosen language."""

    schema: Schema
    locale: str


@dataclass
class Linked:
    """The linked entries and assets one document may write out."""

    entries: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    assets: Mapping[str, dict[str, Any]] = field(default_factory=dict)
    depth: int = 0
    # The content types the admin chose; other linked entries give their title only.
    chosen: frozenset[str] = frozenset()
    # Off while assets are not synced: a linked asset then gives its title, not its file name.
    file_names: bool = False


def type_of(entry: Mapping[str, Any]) -> str:
    system = entry.get("sys")
    return ident(system.get("contentType")) if isinstance(system, dict) else ""


def values(entry: Mapping[str, Any], source: Source) -> Iterator[tuple[str, str | None, Any]]:
    """(field name, language or None, value), in the order of the content model."""
    fields = entry.get("fields")
    if not isinstance(fields, dict):
        return
    kind = source.schema.types.get(type_of(entry))
    names = dict(kind.fields) if kind else {}
    for key in [*(key for key in names if key in fields), *sorted(set(fields) - set(names))]:
        value = fields[key]
        name = names.get(key, key)
        if source.locale != ALL_LOCALES:
            yield name, None, value
            continue
        if not isinstance(value, dict):
            continue
        known = [code for code in source.schema.locales if code in value]
        for code in [*known, *sorted(set(value) - set(known))]:
            yield name, code if len(value) > 1 else None, value[code]


def display_title(entry: Mapping[str, Any], source: Source) -> str:
    """The value of the display field; empty without one or when the type is not known."""
    fields = entry.get("fields")
    kind = source.schema.types.get(type_of(entry))
    value = fields.get(kind.display_field) if kind and isinstance(fields, dict) else None
    if source.locale == ALL_LOCALES and isinstance(value, dict):
        order = [*source.schema.locales, *sorted(value)]
        value = next((value[code] for code in order if one_line(value.get(code))), None)
    return one_line(value)


def title_of(entry: Mapping[str, Any], source: Source) -> str:
    if title := display_title(entry, source):
        return title
    kind = source.schema.types.get(type_of(entry))
    return f"{kind.name if kind else 'Entry'} {ident(entry)}".strip()


def asset_title(asset: Mapping[str, Any], *, file_name: bool = True) -> str:
    fields = asset.get("fields")
    fields = fields if isinstance(fields, dict) else {}
    file = fields.get("file")
    name = file.get("fileName") if file_name and isinstance(file, dict) else None
    return one_line(fields.get("title")) or one_line(name)


def links_of(entry: Mapping[str, Any], source: Source) -> Links:
    """("Entry" or "Asset", id) of every link in the fields and rich texts, in reading order."""
    found: Links = []

    def walk(value: object, nesting: int) -> None:
        if nesting > _MAX_NESTING:
            return
        if isinstance(value, list):
            for part in value:
                walk(part, nesting + 1)
        elif isinstance(value, dict):
            system = value.get("sys")
            if isinstance(system, dict) and system.get("type") == "Link":
                if system.get("linkType") in ("Entry", "Asset") and ident(value):
                    found.append((str(system["linkType"]), ident(value)))
                return
            for part in value.values():
                walk(part, nesting + 1)

    for _, _, value in values(entry, source):
        walk(value, 0)
    return found


class Writer:
    """Writes one entry. A linked entry is written once, so loops end."""

    def __init__(self, source: Source, linked: Linked) -> None:
        self.source = source
        self.linked = linked
        self._written: set[str] = set()
        self._size = 0

    def document(self, entry: Mapping[str, Any]) -> str:
        kind = self.source.schema.types.get(type_of(entry))
        self._written.add(ident(entry))
        text = render_document(
            title_of(entry, self.source),
            fields={"Content type": kind.name if kind else None},
            body=storable(self._fields(entry, 0)),
        )
        if len(text) <= MAX_TEXT_CHARS:
            return text
        return text[:MAX_TEXT_CHARS] + "\n[truncated]\n"

    def _fields(self, entry: Mapping[str, Any], level: int) -> str:
        lines = []
        for name, locale, value in values(entry, self.source):
            text = self._value(value, level).strip()
            if not text:
                continue
            label = f"{name} ({locale})" if locale else name
            lines.append(f"{label}:\n{text}" if "\n" in text else f"{label}: {text}")
        return "\n".join(lines)

    def _value(self, value: object, level: int, nesting: int = 0) -> str:
        if nesting > _MAX_NESTING:
            return ""
        if isinstance(value, bool):
            return "yes" if value else "no"
        if isinstance(value, str):
            return _IMAGE.sub(r"\1", value)
        if isinstance(value, int):
            return str(value)
        if isinstance(value, list):
            parts = [self._value(part, level, nesting + 1) for part in value]
            simple = all("\n" not in part for part in parts)
            return (", " if simple else "\n\n").join(part for part in parts if part)
        if not isinstance(value, dict):
            return ""
        if value.get("nodeType") == "document":
            return self._node(value, level, 0)
        system = value.get("sys")
        if isinstance(system, dict) and system.get("type") == "Link":
            return self._link(str(system.get("linkType")), ident(value), level)
        if isinstance(system, dict) and system.get("type") == "ResourceLink":
            return ""  # points into another space, which this key does not read
        if set(value) == {"lat", "lon"}:
            return f"{value['lat']}, {value['lon']}"
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        except RecursionError:
            return ""

    def _link(self, kind: str, key: str, level: int) -> str:
        if kind == "Asset":
            asset = self.linked.assets.get(key)
            name = asset_title(asset, file_name=self.linked.file_names) if asset else ""
            return f"[File: {name}]" if name else ""
        entry = self.linked.entries.get(key) if kind == "Entry" else None
        if entry is None:
            return ""
        if type_of(entry) not in self.linked.chosen:
            return display_title(entry, self.source)
        title = title_of(entry, self.source)
        if key in self._written or level >= self.linked.depth or self._size > MAX_TEXT_CHARS:
            return title
        self._written.add(key)
        body = self._fields(entry, level + 1)
        self._size += len(body)
        return f"{title}\n{body}" if body else title

    def _node(self, node: object, level: int, nesting: int) -> str:
        if not isinstance(node, dict) or nesting > _MAX_NESTING:
            return ""
        kind = str(node.get("nodeType"))
        data = node.get("data")
        data = data if isinstance(data, dict) else {}
        if kind == "text":
            return str(node.get("value") or "")
        if kind.startswith("embedded-"):
            target = data.get("target")
            system = target.get("sys") if isinstance(target, dict) else None
            link = str(system.get("linkType")) if isinstance(system, dict) else ""
            return self._link(link, ident(target), level)
        if kind == "hr":
            return "---"
        content = node.get("content")
        children = content if isinstance(content, list) else []
        parts = [self._node(child, level, nesting + 1) for child in children]
        if kind == "hyperlink":
            text, uri = "".join(parts), str(data.get("uri") or "")
            return f"{text} ({uri})" if uri and uri != text else text
        if kind in ("unordered-list", "ordered-list"):
            rows = []
            for number, part in enumerate(filter(None, parts), start=1):
                mark = f"{number}." if kind == "ordered-list" else "-"
                rows.append(f"{mark} " + part.replace("\n", "\n  "))
            return "\n".join(rows)
        if kind in ("list-item", "table"):
            return "\n".join(filter(None, parts))
        if kind == "table-row":
            return " | ".join(part.replace("\n", " ") for part in parts)
        if kind == "blockquote":
            return "\n".join(f"> {line}" for part in parts for line in part.split("\n"))
        if kind == "document":
            return "\n\n".join(filter(None, parts))
        text = "".join(parts)
        return f"{_HEADINGS[kind]} {text}" if kind in _HEADINGS and text else text
