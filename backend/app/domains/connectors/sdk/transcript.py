"""Plain-text layout of synced conversations and records.

One layout for every connector keeps chunks, citations, and hashes stable: the same content
always gives the same bytes, so a repeated sync embeds nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime


@dataclass(frozen=True)
class Entry:
    """One message or comment."""

    author: str
    text: str
    created_at: datetime


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    return "\n".join(lines).strip()


def render_document(
    title: str,
    *,
    fields: Mapping[str, str | None] | None = None,
    body: str = "",
    entries: Iterable[Entry] = (),
) -> str:
    """Title, one ``Name: value`` line per filled field, the body, then the entries by time."""
    parts = [_clean(title)]
    lines = [f"{name}: {_clean(value)}" for name, value in (fields or {}).items() if value]
    if lines:
        parts.append("\n".join(lines))
    if cleaned := _clean(body):
        parts.append(cleaned)
    for entry in sorted(entries, key=lambda item: item.created_at):
        text = _clean(entry.text)
        if text:
            when = entry.created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
            parts.append(f"{entry.author.strip()} ({when}):\n{text}")
    return "\n\n".join(parts) + "\n"
