"""Truncation of a tool output that is over its byte budget (R13-03).

A tool output over ``max_output_bytes`` is shortened instead of rejected, so the model still
gets a usable result. The caller redacts the output first; only already-redacted data is cut,
so redacted values stay redacted. The shortened output carries a ``truncation`` block:

- ``truncated`` is always true and ``omitted_items`` counts the list items dropped;
- ``omitted_ids`` lists the identifiers of dropped items (capped), so the model can fetch
  them by ID (for example with ``read_chunks``);
- ``continuation`` names the paging argument and value that continues the listing, when the
  output is a page with an integer ``offset``.

The cut is deterministic: the largest list loses its tail first, then long strings are
shortened. When nothing smaller than the budget can be built the caller still raises.
"""

from __future__ import annotations

import copy
import json
from typing import Any

TRUNCATION_KEY = "truncation"
_OMITTED_IDS_CAP = 20
_ID_KEYS = ("chunk_id", "document_id", "id")
_STRING_FLOOR = 64
_ELLIPSIS = "…"


def size_bytes(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


def _item_id(item: Any) -> str | None:
    if not isinstance(item, dict):
        return None
    for key in _ID_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _with_marker(
    output: dict[str, Any], *, omitted: int, ids: list[str], continuation: dict[str, Any] | None
) -> dict[str, Any]:
    block: dict[str, Any] = {"truncated": True, "omitted_items": omitted}
    if ids:
        block["omitted_ids"] = ids[:_OMITTED_IDS_CAP]
    if continuation is not None:
        block["continuation"] = continuation
    return {**output, TRUNCATION_KEY: block}


def _cut_list(
    output: dict[str, Any], key: str, kept: int, omitted_before: int, ids_before: list[str]
) -> tuple[dict[str, Any], int, list[str]]:
    items: list[Any] = output[key]
    dropped = items[kept:]
    ids = ids_before + [i for i in map(_item_id, dropped) if i is not None]
    if key.endswith("_ids"):  # bare ID lists (deferred/unavailable chunk IDs) stay fetchable
        ids += [i for i in dropped if isinstance(i, str) and i]
    omitted = omitted_before + len(dropped)
    return {**output, key: items[:kept]}, omitted, ids


def _continuation(output: dict[str, Any], key: str, kept: int) -> dict[str, Any] | None:
    offset = output.get("offset")
    if key != "items" or isinstance(offset, bool) or not isinstance(offset, int):
        return None
    return {"argument": "offset", "value": offset + kept}


def _shorten_strings(output: dict[str, Any], limit: int) -> dict[str, Any]:
    """Halve the longest top-level string until the output fits or none can be cut."""
    result = dict(output)
    while size_bytes(result) > limit:
        candidates = [
            (len(value), key)
            for key, value in result.items()
            if isinstance(value, str) and len(value) > _STRING_FLOOR
        ]
        if not candidates:
            break
        _, key = max(candidates)
        value = result[key]
        result[key] = value[: max(_STRING_FLOOR, len(value) // 2)] + _ELLIPSIS
    return result


def truncate_tool_output(output: dict[str, Any], max_bytes: int) -> dict[str, Any] | None:
    """The output shortened to ``max_bytes`` with a truncation block, or ``None`` if it cannot."""
    work = copy.deepcopy(output)
    omitted = 0
    ids: list[str] = []
    continuation: dict[str, Any] | None = None

    def candidate() -> dict[str, Any]:
        return _with_marker(work, omitted=omitted, ids=ids, continuation=continuation)

    lists = sorted(
        (key for key, value in work.items() if isinstance(value, list) and value),
        key=lambda key: size_bytes({key: work[key]}),
        reverse=True,
    )
    for key in lists:
        if size_bytes(candidate()) <= max_bytes:
            break
        total = len(work[key])
        low, high = 0, total  # the largest kept count that fits is searched in [low, high)
        while low < high:
            mid = (low + high + 1) // 2
            trial, trial_omitted, trial_ids = _cut_list(work, key, mid, omitted, ids)
            marked = _with_marker(
                trial,
                omitted=trial_omitted,
                ids=trial_ids,
                continuation=continuation or _continuation(trial, key, mid),
            )
            if size_bytes(marked) <= max_bytes:
                low = mid
            else:
                high = mid - 1
        work, omitted, ids = _cut_list(work, key, low, omitted, ids)
        if low < total:
            continuation = continuation or _continuation(work, key, low)
    if size_bytes(candidate()) > max_bytes:
        overhead = size_bytes(candidate()) - size_bytes(work)
        work = _shorten_strings(work, max_bytes - overhead)
    shaped = candidate()
    if size_bytes(shaped) > max_bytes and ids:
        ids = []
        shaped = candidate()
    if size_bytes(shaped) > max_bytes:
        return None
    return _align_paging(shaped, continuation)


def _align_paging(shaped: dict[str, Any], continuation: dict[str, Any] | None) -> dict[str, Any]:
    """Point the page's own paging fields at the continuation of the cut page.

    ``next_offset`` and ``has_more`` were computed for the untruncated page; left as they
    are, a model following ``next_offset`` would skip the dropped items.
    """
    if continuation is None:
        return shaped
    aligned = dict(shaped)
    if "next_offset" in aligned:
        aligned["next_offset"] = continuation["value"]
    if "has_more" in aligned:
        aligned["has_more"] = True
    return aligned
