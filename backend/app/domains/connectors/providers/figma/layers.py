"""Pure functions: the layer tree of a Figma file to text in reading order."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

# Layers whose name says what a part of a page is about, when they lie directly on it.
_NAMED = frozenset({"FRAME", "SECTION", "COMPONENT", "COMPONENT_SET"})
# Figma keeps the children of these in reading order already.
_ORDERED_LAYOUTS = frozenset({"HORIZONTAL", "VERTICAL"})


def children_of(node: dict[str, Any]) -> list[dict[str, Any]]:
    found = node.get("children")
    return [child for child in found if isinstance(child, dict)] if isinstance(found, list) else []


def _box(node: dict[str, Any]) -> tuple[float, float, float] | None:
    """Left, top, and height."""
    box = node.get("absoluteBoundingBox")
    if not isinstance(box, dict):
        return None
    values = [box.get(name) for name in ("x", "y", "height")]
    if not all(isinstance(value, int | float) for value in values):
        return None
    x, y, height = (float(value) for value in values if value is not None)
    return x, y, height


def reading_order(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Children row by row, each row from left to right.

    Figma lists children by depth, so the order on the canvas comes from their position. A child
    belongs to a row when it starts above the middle of the row's first child.
    """
    children = children_of(node)
    if node.get("type") == "TABLE" or node.get("layoutMode") in _ORDERED_LAYOUTS:
        return children
    placed = [(box, child) for child in children if (box := _box(child)) is not None]
    placed.sort(key=lambda entry: (entry[0][1], entry[0][0]))
    lines: list[list[tuple[tuple[float, float, float], dict[str, Any]]]] = []
    middle = 0.0
    for box, child in placed:
        if not lines or box[1] >= middle:
            lines.append([])
            middle = box[1] + box[2] / 2
        lines[-1].append((box, child))
    ordered = [child for line in lines for _, child in sorted(line, key=lambda entry: entry[0][:2])]
    return ordered + [child for child in children if _box(child) is None]


def _parts(page: dict[str, Any]) -> Iterator[str]:
    """A walk without recursion: files can be nested deeper than Python allows."""
    # Each entry: the layer, and whether it lies directly on the page or in a section.
    stack = [(child, True) for child in reversed(reading_order(page))]
    previous = ""
    while stack:
        node, on_page = stack.pop()
        if node.get("visible") is False:
            continue
        name = str(node.get("name") or "").strip()
        if on_page and node.get("type") in _NAMED and name:
            previous = ""
            yield f"\n## {name}"
        text = str(node.get("characters") or "").strip()
        # The same words directly after each other are a shadow or a copied layer.
        if text and text != previous:
            previous = text
            yield text
        inside = on_page and node.get("type") == "SECTION"
        stack.extend((child, inside) for child in reversed(reading_order(node)))


def page_text(page: dict[str, Any], *, limit: int) -> str:
    """The name of a page, the names of its frames, and its text, at most ``limit`` signs."""
    lines = [f"# {str(page.get('name') or '').strip() or 'Page'}"]
    size = len(lines[0])
    for part in _parts(page):
        size += len(part) + 1
        if size > limit:
            lines.append("(This page holds more text than can be read.)")
            break
        lines.append(part)
    return "\n".join(lines)
