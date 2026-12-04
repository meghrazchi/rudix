"""Deterministic query-time filters read from the question (1.2.0, R12-10).

The filters name a file type ("the PDF files") or a document year range ("documents from
2023", "reports since 2021"). They narrow the already authorised document ids before the
vector and keyword searches, so fewer candidates reach rerank. Collection scope is resolved
earlier by the source scope service and is not repeated here.

No model call is made; the patterns are anchored on a document noun so that a question about
a topic ("how do I export to PDF") does not filter anything. The filters only ever narrow a
set the principal may already read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_FILE_TYPES: dict[str, str] = {
    "pdf": "pdf",
    "docx": "docx",
    "word": "docx",
    "txt": "txt",
    "text": "txt",
}
_TYPE_WORDS = "|".join(sorted(_FILE_TYPES, key=len, reverse=True))
_TYPE_NOUN = re.compile(
    rf"\b(?P<kind>{_TYPE_WORDS})s?\s+(?:files?|documents?|docs?|reports?)\b", re.IGNORECASE
)
_TYPE_IN = re.compile(r"\b(?:in|from)\s+(?:the\s+)?(?P<kind>pdf|docx|txt)s?\b", re.IGNORECASE)
_NOUN = r"(?:documents?|docs?|files?|reports?|uploads?|policies|contracts?|papers?)"
_YEAR = r"(?P<year>(?:19|20)\d{2})"
_RANGE = re.compile(
    rf"\b{_NOUN}\s+(?:from|between)\s+{_YEAR}\s+(?:to|and|-)\s+(?P<end>(?:19|20)\d{{2}})\b",
    re.IGNORECASE,
)
_SINCE = re.compile(rf"\b{_NOUN}\s+(?:since|after)\s+{_YEAR}\b", re.IGNORECASE)
_BEFORE = re.compile(rf"\b{_NOUN}\s+(?:before|until)\s+{_YEAR}\b", re.IGNORECASE)
_IN_YEAR = re.compile(rf"\b{_NOUN}\s+(?:from|of|in|dated)\s+{_YEAR}\b", re.IGNORECASE)


@dataclass(frozen=True)
class QueryFilters:
    file_types: tuple[str, ...] = ()
    year_from: int | None = None
    year_to: int | None = None

    @property
    def empty(self) -> bool:
        return not self.file_types and self.year_from is None and self.year_to is None

    def kinds(self) -> list[str]:
        """Names of the applied filters, for logs and metrics (never their values)."""
        names: list[str] = []
        if self.file_types:
            names.append("file_type")
        if self.year_from is not None or self.year_to is not None:
            names.append("year")
        return names


def extract_query_filters(question: str) -> QueryFilters:
    """Read file-type and year filters from the question; empty when none is named."""
    kinds: list[str] = []
    for pattern in (_TYPE_NOUN, _TYPE_IN):
        for match in pattern.finditer(question):
            kind = _FILE_TYPES[match.group("kind").lower()]
            if kind not in kinds:
                kinds.append(kind)
    year_from: int | None = None
    year_to: int | None = None
    if (match := _RANGE.search(question)) is not None:
        first, last = int(match.group("year")), int(match.group("end"))
        year_from, year_to = min(first, last), max(first, last)
    elif (match := _SINCE.search(question)) is not None:
        year_from = int(match.group("year"))
    elif (match := _BEFORE.search(question)) is not None:
        year_to = int(match.group("year"))
    elif (match := _IN_YEAR.search(question)) is not None:
        year_from = year_to = int(match.group("year"))
    return QueryFilters(file_types=tuple(sorted(kinds)), year_from=year_from, year_to=year_to)
