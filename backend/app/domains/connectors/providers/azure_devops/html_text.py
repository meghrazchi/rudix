"""Rich text of work items and comments to plain text with line breaks."""

from __future__ import annotations

import re

from app.domains.connectors.sdk.html_text import SafeHTMLParser

_BLOCKS = frozenset(
    "address blockquote br dd div dl dt h1 h2 h3 h4 h5 h6 hr li ol p pre table tr ul".split()
)
_CELLS = frozenset({"td", "th"})
_SKIPPED = frozenset({"script", "style"})


class _Extractor(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIPPED:
            self._skipping = True
        elif tag in _BLOCKS:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED:
            self._skipping = False
        elif tag in _CELLS:
            self.parts.append(" | ")
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(re.sub(r"\s+", " ", data))


def html_to_text(html: str) -> str:
    extractor = _Extractor()
    extractor.feed(html)
    extractor.close()
    lines = (
        re.sub(r"[ \xa0]+", " ", line).strip(" |") for line in "".join(extractor.parts).split("\n")
    )
    return "\n".join(line for line in lines if line and line != "-")


def without_comments(text: str) -> str:
    """Markdown as readers see it: without HTML comments, which templates and attacks hide in."""
    parts: list[str] = []
    rest = text
    while True:
        before, opening, hidden = rest.partition("<!--")
        parts.append(before)
        _, closing, rest = hidden.partition("-->")
        if not closing:  # no comment, or one without an end: keep its text
            return "".join([*parts, opening, hidden]).strip()
