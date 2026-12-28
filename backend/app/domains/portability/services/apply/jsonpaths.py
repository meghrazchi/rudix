"""A tiny JSON path walker for the registry ``json_refs`` paths (R17-07).

Supported segments: ``$`` (root), ``.name`` (object key), ``[*]`` (every list element).
Missing parts are ignored; a leaf is replaced by ``fn(leaf)``. Lists that lose their leaf
(``fn`` returned ``None``) drop the element.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

_SEGMENT = re.compile(r"\[\*\]|\.[A-Za-z_][A-Za-z0-9_]*")


def segments(path: str) -> list[str]:
    if not path.startswith("$"):
        raise ValueError("a JSON path starts with $")
    rest = path[1:]
    parsed = _SEGMENT.findall(rest)
    if "".join(parsed) != rest:
        raise ValueError("unsupported JSON path")
    return parsed


def map_path(data: Any, path: str, fn: Callable[[Any], Any]) -> Any:
    return _walk(data, segments(path), fn)


def _walk(node: Any, parts: list[str], fn: Callable[[Any], Any]) -> Any:
    if not parts:
        return fn(node)
    head, tail = parts[0], parts[1:]
    if head == "[*]":
        if not isinstance(node, list):
            return node
        mapped = [_walk(item, tail, fn) for item in node]
        return [item for item in mapped if item is not None]
    key = head[1:]
    if isinstance(node, dict) and key in node:
        return {**node, key: _walk(node[key], tail, fn)}
    return node
