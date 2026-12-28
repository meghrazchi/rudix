"""Half characters and endless nesting in an answer do not end a sync."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.domains.connectors.sdk.json_text import read_json, whole_characters


@pytest.mark.parametrize("kind", [str, bytes])
def test_half_characters_are_marked_and_pairs_stay(kind: type) -> None:
    text = (
        r'{"a\ud83d": ["\ud83d\ude80", "cut \uD83D", "gr\u00fc\u00df", 1, null, {"b": "\udE80"}]}'
    )
    body = text if kind is str else text.encode()
    assert read_json(body) == {
        "a\ufffd": ["\U0001f680", "cut \ufffd", "gr\u00fc\u00df", 1, None, {"b": "\ufffd"}]
    }


def test_plain_answers_and_numbers() -> None:
    assert read_json(b'{"a": 1.10}', parse_float=Decimal) == {"a": Decimal("1.10")}
    assert whole_characters({"a": ["b", True]}) == {"a": ["b", True]}


@pytest.mark.parametrize("body", [b"", b"<html>", "[" * 200_000, b"\xff\xfe\xfd"])
def test_unreadable_answers_are_value_errors(body: bytes | str) -> None:
    with pytest.raises(ValueError):
        read_json(body)
