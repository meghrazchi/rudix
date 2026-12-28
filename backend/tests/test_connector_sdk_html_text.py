"""Character references of any length are read, in texts, attributes, and plain strings."""

from __future__ import annotations

import pytest

from app.domains.connectors.sdk.html_text import SafeHTMLParser, unescape

LONG = "&#" + "9" * 5000


class _Collector(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.found.extend(value or "" for _, value in attrs)

    def handle_data(self, data: str) -> None:
        self.found.append(data)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a &amp; b &#65; &#x42;", "a & b A B"),
        (f"a {LONG}; b", "a \ufffd b"),
        (f"a {LONG} b", "a \ufffd b"),
        ("&#" + "0" * 5000 + "65;", "\ufffd"),
    ],
)
def test_unescape(text: str, expected: str) -> None:
    assert unescape(text) == expected


def test_parser_reads_long_numbers_in_text_and_attributes() -> None:
    parser = _Collector()
    parser.feed(f'<a href="x{LONG};">one {LONG}; &amp; two</a>')
    parser.close()
    assert parser.found == ["x\ufffd", "one \ufffd & two"]
