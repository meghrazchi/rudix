"""JSON answers of a source, read without trusting them.

JSON may hold half of a character pair (a text cut in the middle of an emoji), which can be
neither stored nor hashed, and lists nested deeper than Python follows. Both would end the sync
of a whole source because of one text.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

_HALF = re.compile("[\ud800-\udfff]")
_UNKNOWN = "\N{REPLACEMENT CHARACTER}"


class NestedTooDeeplyError(ValueError):
    """The answer is JSON, but nested deeper than Python follows."""


def whole_characters(value: Any) -> Any:
    """``value``, as ``json`` returns it, with a mark in place of each half character."""
    if isinstance(value, str):
        return value if value.isascii() else _HALF.sub(_UNKNOWN, value)
    if isinstance(value, list):
        return [whole_characters(entry) for entry in value]
    if isinstance(value, dict):
        return {whole_characters(key): whole_characters(entry) for key, entry in value.items()}
    return value


def read_json(body: bytes | bytearray | str, *, parse_float: Callable[[str], Any] = float) -> Any:
    """``json.loads`` for any answer; what cannot be read is a ``ValueError``."""
    try:
        value = json.loads(body, parse_float=parse_float)
        # Halves can only arrive written out, as in \ud83d.
        escaped = "\\ud" in body.lower() if isinstance(body, str) else b"\\ud" in body.lower()
        return whole_characters(value) if escaped else value
    except RecursionError:
        raise NestedTooDeeplyError("The answer is nested too deeply.") from None
