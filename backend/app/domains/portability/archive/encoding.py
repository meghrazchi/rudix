"""Stable row encoding and NDJSON helpers (R17-02).

Encoding rules (``encode_value``):

- ``None``, ``bool``, ``int``, ``str`` stay as they are; finite ``float`` only.
- ``UUID`` -> canonical lowercase string; ``Enum`` -> its value.
- ``datetime`` -> RFC 3339 UTC with microseconds and a ``Z`` suffix (naive means UTC).
- ``date`` / ``time`` -> ISO 8601; ``Decimal`` -> plain string (finite only).
- ``bytes`` -> base64 string; ``dict`` / ``list`` / ``tuple`` -> recursively encoded.

Decoding needs the column kind (``decode_value``) because JSON alone cannot tell a UUID
string from a text string. Rows are written with sorted keys, so output is deterministic.
Errors never contain the offending value.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
from collections.abc import Iterator, Mapping
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import Enum
from typing import IO, Any, Final, Literal
from uuid import UUID

from app.domains.portability.archive.errors import (
    ArchiveEncodingError,
    ArchiveFormatError,
    ArchiveLimitError,
)

ValueKind = Literal[
    "str", "int", "float", "bool", "uuid", "datetime", "date", "time", "decimal", "bytes", "json"
]
VALUE_KINDS: Final[frozenset[str]] = frozenset(
    {"str", "int", "float", "bool", "uuid", "datetime", "date", "time", "decimal", "bytes", "json"}
)


def format_datetime(value: datetime) -> str:
    try:
        aware = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    except OverflowError as exc:
        raise ArchiveEncodingError("datetime is out of range") from exc
    return aware.isoformat(timespec="microseconds").replace("+00:00", "Z")


def encode_value(value: Any) -> Any:
    """Return the JSON-native form of ``value`` (see module docstring)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Enum):
        return encode_value(value.value)
    if isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ArchiveEncodingError("non finite float cannot be archived")
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return format_datetime(value)
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ArchiveEncodingError("non finite decimal cannot be archived")
        return format(value, "f")
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode("ascii")
    if isinstance(value, Mapping):
        return {_key(k): encode_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_value(v) for v in value]
    raise ArchiveEncodingError(f"unsupported value type {type(value).__name__}")


def _key(key: object) -> str:
    if not isinstance(key, str):
        raise ArchiveEncodingError("row keys must be strings")
    return key


def encode_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {_key(k): encode_value(v) for k, v in row.items()}


def dumps_row(row: Mapping[str, Any]) -> bytes:
    """One NDJSON line (UTF-8, sorted keys, compact, ``\\n`` terminated)."""
    try:
        text = json.dumps(
            encode_row(row),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        return text.encode("utf-8") + b"\n"
    except (UnicodeEncodeError, ValueError, TypeError, RecursionError) as exc:
        raise ArchiveEncodingError("row cannot be encoded") from exc


def dump_json_document(payload: Mapping[str, Any]) -> bytes:
    """Pretty, sorted JSON for manifest and report; refuses NaN and Infinity."""
    try:
        text = json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False)
        return text.encode("utf-8")
    except (UnicodeEncodeError, ValueError, TypeError, RecursionError) as exc:
        raise ArchiveEncodingError("document cannot be encoded") from exc


def _bad(kind: str) -> ArchiveEncodingError:
    return ArchiveEncodingError(f"invalid {kind} value")


def _decode_scalar(value: Any, kind: str) -> Any:
    if kind == "str":
        if isinstance(value, str):
            return value
    elif kind == "int":
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    elif kind == "float":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return _finite_float(value)
    elif kind == "bool":
        if isinstance(value, bool):
            return value
    elif kind == "json":
        return value
    elif isinstance(value, str):
        return _decode_text(value, kind)
    raise _bad(kind)


def _finite_float(value: int | float) -> float:
    try:
        number = float(value)
    except OverflowError as exc:
        raise _bad("float") from exc
    if not math.isfinite(number):
        raise _bad("float")
    return number


def _decode_text(value: str, kind: str) -> Any:
    try:
        if kind == "uuid":
            return UUID(value)
        if kind == "datetime":
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None:
                raise _bad(kind)
            return parsed.astimezone(UTC)
        if kind == "date":
            return date.fromisoformat(value)
        if kind == "time":
            return time.fromisoformat(value)
        if kind == "decimal":
            number = Decimal(value)
            if not number.is_finite():
                raise _bad(kind)
            return number
        return base64.b64decode(value, validate=True)  # kind == "bytes"
    except (ValueError, ArithmeticError, binascii.Error) as exc:
        raise _bad(kind) from exc


def decode_value(value: Any, kind: ValueKind) -> Any:
    """Inverse of ``encode_value`` for a column of the given kind; ``None`` stays ``None``."""
    if kind not in VALUE_KINDS:
        raise ArchiveEncodingError("unknown value kind")
    if value is None:
        return None
    return _decode_scalar(value, kind)


def decode_row(raw: Mapping[str, Any], kinds: Mapping[str, ValueKind]) -> dict[str, Any]:
    """Decode known columns by kind; columns without a kind are passed through (json)."""
    return {name: decode_value(value, kinds.get(name, "json")) for name, value in raw.items()}


def _reject_constant(_name: str) -> Any:
    raise ValueError("non finite number")


def _reject_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _parse_float(text: str) -> float:
    number = float(text)
    if not math.isfinite(number):
        raise ValueError("non finite number")
    return number


def loads_strict(data: bytes) -> Any:
    """Parse JSON refusing NaN, Infinity, duplicate keys, bad UTF-8, and absurd nesting."""
    try:
        return json.loads(
            data.decode("utf-8"),
            parse_constant=_reject_constant,
            parse_float=_parse_float,
            object_pairs_hook=_reject_duplicates,
        )
    except (UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise ArchiveFormatError("invalid JSON in archive", code="archive_json_invalid") from exc


def iter_ndjson(stream: IO[bytes], max_row_bytes: int) -> Iterator[dict[str, Any]]:
    """Yield one object per line, never reading more than ``max_row_bytes`` for a line."""
    while True:
        line = stream.readline(max_row_bytes + 2)
        if not line:
            return
        body = line[:-1] if line.endswith(b"\n") else line
        if len(body) > max_row_bytes:
            raise ArchiveLimitError("a row exceeds the size limit", code="archive_row_too_large")
        if not line.endswith(b"\n") or not body:
            raise ArchiveFormatError("malformed NDJSON line", code="archive_json_invalid")
        row = loads_strict(body)
        if not isinstance(row, dict):
            raise ArchiveFormatError("NDJSON line is not an object", code="archive_json_invalid")
        yield row
