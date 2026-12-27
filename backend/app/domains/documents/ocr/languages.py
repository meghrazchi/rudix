"""Which language data reads a page: installed packs, script, and frequent words."""

from __future__ import annotations

import re

_WORD = re.compile(r"[^\W\d_]+")
_MIN_HITS = 4
# Frequent function words; words shared by two of the languages are left out.
_FREQUENT: dict[str, frozenset[str]] = {
    "eng": frozenset("the and of to is that for with this are be by not or from which".split()),
    "deu": frozenset(
        "der die das und ist nicht ein eine zu den mit von auf für im dem werden bei oder wird".split()
    ),
    "fra": frozenset(
        "le les des est une dans que pour qui par sur pas au avec sont être ou du et".split()
    ),
    "spa": frozenset("el los las una por con para del se al como más pero son su y".split()),
    "ara": frozenset("في من على إلى أن هذا التي عن مع هذه كل ما لا أو تم يتم يجب".split()),
    "fas": frozenset("و در به از که این را با است برای آن یک می شود هر تا باید کرد".split()),
}
_SCRIPT_LANGUAGES = {"Arabic": ("fas", "ara")}
_PERSIAN_LETTERS = re.compile("[پچژگ]")


def guess_language(text: str) -> str | None:
    """The language whose frequent words are clearly the most common; None when unsure."""
    words = [word.casefold() for word in _WORD.findall(text)]
    hits = {code: sum(word in known for word in words) for code, known in _FREQUENT.items()}
    if _PERSIAN_LETTERS.search(text):
        hits["ara"] = 0
    ranked = sorted(hits, key=lambda code: hits[code], reverse=True)
    best, second = hits[ranked[0]], hits[ranked[1]]
    return ranked[0] if best >= _MIN_HITS and best >= 1.5 * second else None


def usable(codes: list[str], installed: frozenset[str]) -> list[str]:
    """The installed ones of the wanted languages."""
    return [code for code in codes if code in installed]


def for_script(script: str, installed: frozenset[str]) -> list[str]:
    """Languages to try for a script Tesseract detected (beyond Latin)."""
    return usable(list(_SCRIPT_LANGUAGES.get(script, ())), installed)
