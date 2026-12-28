"""Smartsheet: rows as text, and groups whose hashes stay when the sheet changes order."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from app.domains.connectors.providers.smartsheet import normalizer
from app.domains.connectors.providers.smartsheet.normalizer import (
    Scope,
    Sheet,
    cell_text,
    columns_of,
    comment_entries,
    group_item,
    group_rows,
    moment,
)
from app.domains.connectors.schemas.access import ItemAccess

_SHEET = Sheet(
    id="1",
    name="Plan",
    url="https://app.smartsheet.com/sheets/abc",
    modified_at=datetime(2026, 1, 2, tzinfo=UTC),
    access=ItemAccess.restricted([]),
    columns=((1, "Task"), (2, "Status")),
    primary=1,
)


def _row(number: int, parent: int | None = None, text: str = "x") -> dict[str, Any]:
    return {
        "id": number,
        "parentId": parent,
        "cells": [{"columnId": 1, "value": f"{text}{number}"}, {"columnId": 2, "value": "open"}],
    }


def _hashes(rows: list[dict[str, Any]]) -> set[str]:
    scope = Scope(uuid4(), uuid4(), None)
    return {
        group_item(scope, _SHEET, group)[0].content_hash for group in group_rows(_SHEET, rows, {})
    }


def test_groups_stay_when_rows_move_or_one_is_added() -> None:
    rows = [_row(n) for n in range(1000, 1200)]
    before = _hashes(rows)
    assert len(before) > 5
    assert _hashes(rows[::-1]) == before
    assert len(_hashes([*rows, _row(1100500)]) - before) <= 2
    assert len(before - _hashes(rows[1:])) <= 2


def test_a_row_stays_with_the_rows_under_it_and_large_groups_are_cut() -> None:
    rows = [_row(5), _row(3, parent=5), _row(4, parent=3), _row(1)]
    assert [[row["id"] for row in family] for family in normalizer.families(rows)] == [
        [1],
        [5, 3, 4],
    ]
    # A loop of parents never hangs.
    assert normalizer.families([_row(1, parent=2), _row(2, parent=1)])
    big = [_row(1)] + [_row(n, parent=1) for n in range(2, 100)]
    assert max(len(group) for group in group_rows(_SHEET, big, {})) == normalizer.MAX_ROWS
    long = [_row(n, parent=1 if n > 1 else None, text="y" * 9000) for n in range(1, 4)]
    assert [len(group) for group in group_rows(_SHEET, long, {})] == [1, 1, 1]
    assert group_rows(_SHEET, [{"id": 7, "cells": []}], {}) == []


def test_cells_links_formulas_and_comments() -> None:
    assert cell_text({"value": True}) == "Yes" and cell_text({"value": False}) == "No"
    assert cell_text({"value": 3, "formula": "=1+2"}) == "3"
    assert cell_text({"value": "a", "displayValue": "A"}) == "A"
    link = {"value": "Spec", "hyperlink": {"url": "https://example.test/s"}}
    assert cell_text(link) == "Spec <https://example.test/s>"
    assert cell_text({"hyperlink": {"url": "javascript:x"}}) == ""
    assert cell_text({"value": "Other", "hyperlink": {"sheetId": 5}}) == "Other"
    entries = comment_entries(
        [{"comments": [{"text": "hi"}, "bad", {"createdBy": {"name": "A"}, "text": " "}]}]
    )
    assert [(e.author, e.text) for e in entries] == [("Someone", "hi"), ("A", " ")]
    block = normalizer.row_block(_SHEET, {"id": 1, "cells": []}, None, entries)
    assert block.startswith("Row: (untitled)\nSomeone (")


def test_columns_and_times() -> None:
    assert columns_of([{"id": 2, "title": "B"}, {"id": 3, "primary": True}]) == (
        ((2, "B"), (3, "Column")),
        3,
    )
    assert columns_of([{"id": 2}])[1] == 2
    assert columns_of(None) == ((), None)
    assert moment("2026-01-02T03:04:05").tzinfo is UTC
    assert moment(None).year == 1970
