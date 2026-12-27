"""What a document is called, read from its file name (pure functions, no model call).

- ``version_of_name`` splits "Travel Policy v2 (1)" into its family "Travel Policy" and a
  sortable version. Only words that mean a version count. Years, dates and quarters stay in
  the family: "Report Q1" and "Report Q2" are two documents, not two versions.
- ``identifiers_in`` finds document numbers such as "PO-4711". Standards, algorithms and
  periods ("ISO-27001", "SHA-256", "Q1-2025") look the same and are left out.
- ``canonical_url`` maps the links people copy for one item to one key.
- ``shared_sentences`` says how much of two texts is the same, sentence by sentence.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.domains.documents.extraction.reference_extractor import normalize_title, normalize_url

_SEPARATED = r"(?:^|(?<=[\s_\-.,(\[]))"
_NUMBERED = re.compile(
    _SEPARATED + r"(?:v|ver|vers|version|versión|rev|revision|révision|revisión|fassung"
    r"|الإصدار|إصدار|النسخة|نسخة|نسخه|ویرایش)[\s._\-]*(\d{1,4}(?:[._]\d{1,4}){0,2})"
    r"(?=$|[\s_\-.,)\]])",
    re.IGNORECASE,
)
_DRAFT = "draft|entwurf|brouillon|borrador|مسودة|پیش‌نویس"
_FINAL = "final|endfassung|définitif|definitif|definitivo|نهائي|نهایی"
_COPY = "copy|kopie|copie|copia|نسخة منه|رونوشت"
_STATE = re.compile(
    rf"[\s_\-.(\[]+(?:(?P<draft>{_DRAFT})|(?P<final>{_FINAL})|(?:{_COPY})|\(?\d{{1,2}}\))[)\]]*\s*$",
    re.IGNORECASE,
)

# What stands before the dash in names of standards, algorithms, periods and the like.
_NOT_A_DOCUMENT = re.compile(
    r"(?:ISO|IEC|EN|DIN|ANSI|IEEE|RFC|NIST|SOC|PCI|GDPR|TLS|SSL|SHA|AES|RSA|MD|UTF|HTTP|USB"
    r"|COVID|SARS|ISBN|ISSN|UTC|GMT|CET|CEST|EST|PST|CVE|CWE|FY|CY|HY|Q[1-4]|H[12]|KW|CW|TOP)-",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"[.!?؟。\n|]+(?:\s+|$)")
_MIN_SENTENCE_CHARS = 12

# Path parts that open an item in a certain way ("/edit", "/view") rather than name it.
_AFTER_ID = re.compile(r"(/(?:d|pages|folders)/[^/]+)/.*$")
_NOTION_ID = re.compile(r"^/(?:.*[/\-])?([0-9a-f]{32})$")


@dataclass(frozen=True)
class NameVersion:
    family: str
    # Sortable: (draft -1, final 1, else 0) after the version number. Empty: no marker.
    order: tuple[int, ...] = ()

    @property
    def numbered(self) -> bool:
        return len(self.order) > 1


def version_of_name(stem: str) -> NameVersion:
    """The family of a file name (normalized title) and its place in the family."""
    rest, state = stem, 0
    marked = False
    while (found := _STATE.search(rest)) is not None:
        state = state or (-1 if found["draft"] else 1 if found["final"] else 0)
        marked = marked or bool(found["draft"] or found["final"])
        rest = rest[: found.start()]
    numbers: tuple[int, ...] = ()
    found = _NUMBERED.search(rest)
    if found is not None:
        numbers = tuple(int(part) for part in re.split(r"[._]", found[1]))
        rest = f"{rest[: found.start()]} {rest[found.end() :]}"
    family = normalize_title(rest)
    if not family:
        return NameVersion(normalize_title(stem))
    if numbers:
        return NameVersion(family, (*numbers, *[0] * (3 - len(numbers)), state))
    return NameVersion(family, (state,) if marked else ())


def identifiers_in(text: str, patterns: Sequence[re.Pattern[str]]) -> list[str]:
    """Distinct document numbers in reading order, without standards and periods."""
    found: dict[str, None] = {}
    for pattern in patterns:
        for match in pattern.finditer(text):
            if is_document_number(match.group(0)):
                found.setdefault(match.group(0))
    return list(found)


def is_document_number(value: str) -> bool:
    return _NOT_A_DOCUMENT.match(value) is None


def canonical_url(url: str) -> str | None:
    """One key for the links to an item: without the way it is opened and the page title."""
    normalized = normalize_url(url)
    if normalized is None:
        return None
    parts = urlsplit(normalized)
    path = _AFTER_ID.sub(r"\1", parts.path).replace("/pull/", "/issues/")
    if parts.netloc.removeprefix("www.").startswith("notion."):
        path = _NOTION_ID.sub(r"/\1", path)
    query = f"?{parts.query}" if parts.query else ""
    return f"{parts.netloc.removeprefix('www.')}{path}{query}"


def _sentences(texts: Iterable[str]) -> set[str]:
    return {
        sentence
        for text in texts
        for part in _SENTENCE_END.split(text)
        if len(sentence := normalize_title(part)) >= _MIN_SENTENCE_CHARS
    }


def shared_sentences(first: Iterable[str], second: Iterable[str]) -> float | None:
    """Share of the shorter text's sentences the other one has; ``None`` without text."""
    a, b = _sentences(first), _sentences(second)
    if not a or not b:
        return None
    return len(a & b) / min(len(a), len(b))
