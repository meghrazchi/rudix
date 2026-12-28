"""Article HTML to plain text with line breaks; scripts, styles, and images are dropped."""

from __future__ import annotations

import re

from app.domains.connectors.sdk.html_text import SafeHTMLParser

_BLOCKS = frozenset(
    "address article blockquote br dd div dl dt figure footer h1 h2 h3 h4 h5 h6 header hr li ol "
    "p pre section table tr ul".split()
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
