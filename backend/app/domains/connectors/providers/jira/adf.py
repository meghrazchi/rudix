"""Atlassian document format to plain text."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

MAX_DEPTH = 60
_BLOCKS = {"paragraph", "heading", "codeBlock", "blockCard", "embedCard"}
_LISTS = {"bulletList", "orderedList", "taskList", "decisionList"}


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _list_of(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _children(node: dict[str, Any]) -> list[dict[str, Any]]:
    return [child for child in _list_of(node.get("content")) if isinstance(child, dict)]


def _date(timestamp: object) -> str:
    try:
        return datetime.fromtimestamp(int(str(timestamp)) / 1000, UTC).strftime("%Y-%m-%d")
    except (ValueError, OverflowError, OSError):
        return ""


def _text(node: dict[str, Any]) -> str:
    text = str(node.get("text") or "")
    for mark in _list_of(node.get("marks")):
        href = str(_dict(_dict(mark).get("attrs")).get("href") or "")
        if href and href != text:
            text = f"{text} ({href})"
    return text


def _leaf(node: dict[str, Any]) -> str | None:
    kind, attrs = node.get("type"), _dict(node.get("attrs"))
    if kind == "text":
        return _text(node)
    if kind == "hardBreak":
        return "\n"
    if kind in {"mention", "status"}:
        return str(attrs.get("text") or "")
    if kind == "emoji":
        return str(attrs.get("text") or attrs.get("shortName") or "")
    if kind == "date":
        return _date(attrs.get("timestamp"))
    if kind in {"inlineCard", "blockCard", "embedCard"}:
        return str(attrs.get("url") or "")
    if kind in {"media", "mediaInline"}:
        return str(attrs.get("alt") or "")
    return None


def _list(node: dict[str, Any], depth: int) -> str:
    lines = []
    for number, child in enumerate(_children(node), start=1):
        if child.get("type") in _LISTS:  # a nested task list has no item around it
            lines.append("  " + _render(child, depth + 1).replace("\n", "\n  "))
            continue
        bullet = f"{number}. " if node.get("type") == "orderedList" else "- "
        lines.append(bullet + _render(child, depth + 1).strip().replace("\n", "\n  "))
    return "\n".join(lines)


def _render(node: dict[str, Any], depth: int) -> str:
    if depth > MAX_DEPTH:
        return ""
    leaf = _leaf(node)
    if leaf is not None:
        return leaf
    kind = node.get("type")
    if kind in _LISTS:
        return _list(node, depth)
    if kind == "tableRow":
        cells = (_render(cell, depth + 1) for cell in _children(node))
        return " | ".join(" ".join(cell.split()) for cell in cells)
    children = _children(node)
    parts = [(child, _render(child, depth + 1)) for child in children]
    if kind in _BLOCKS or all(_leaf(child) is not None for child in children):
        return "".join(text for _, text in parts)
    title = str(_dict(node.get("attrs")).get("title") or "") if kind != "doc" else ""
    separator = "\n" if kind in {"table", "listItem"} else "\n\n"
    return separator.join(text for text in (title, *(text for _, text in parts)) if text.strip())


def adf_to_text(value: object) -> str:
    """Readable text of a document, or of the plain string some old fields still hold."""
    if isinstance(value, str):
        return value
    return _render(_dict(value), 0).strip()


def has_media(value: object, depth: int = 0) -> bool:
    """Whether a file is attached inside the document."""
    node = _dict(value)
    if depth > MAX_DEPTH or node.get("type") in {"media", "mediaInline"}:
        return True
    return any(has_media(child, depth + 1) for child in _children(node))
