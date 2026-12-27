"""Which pages need OCR: no text, a text layer that is wrong, or pictures on the page."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from enum import StrEnum

from app.domains.documents.extraction.models import PageExtractionResult

_CID = re.compile(r"\(cid:\d+\)")
_LATIN = re.compile(r"[a-z]")
_MIN_LETTERS = 120
_MIN_LIKENESS = 0.62
_UNREADABLE_SHARE = 0.1
# Mean letter shares (percent) of English, German, French, and Spanish running text.
_LETTERS = {
    "a": 9.0, "b": 1.4, "c": 3.2, "d": 4.5, "e": 14.5, "f": 1.4, "g": 1.7, "h": 3.0,
    "i": 7.1, "j": 0.4, "k": 0.5, "l": 4.6, "m": 2.7, "n": 7.6, "o": 6.2, "p": 2.2,
    "q": 0.6, "r": 6.6, "s": 7.2, "t": 6.7, "u": 4.4, "v": 1.2, "w": 1.1, "x": 0.2,
    "y": 0.8, "z": 0.5,
}  # fmt: skip


class OcrNeed(StrEnum):
    none = "none"
    full = "full"  # recognize the page; the result replaces the text layer
    pictures = "pictures"  # keep the text layer and read the pictures beside it


def is_broken_text(text: str) -> bool:
    """Whether a text layer cannot be what the page shows.

    Fonts without a correct character map give private-use or replacement characters,
    ``(cid:12)`` codes, or other letters than the printed ones; the last case shows in
    letter frequencies no Latin-script language has.
    """
    visible = [char for char in text if not char.isspace()]
    if not visible:
        return False
    codes = sum(len(match) for match in _CID.findall(text))
    unreadable = sum(
        1
        for char in visible
        if char == "\ufffd" or unicodedata.category(char) in {"Co", "Cn", "Cc"}
    )
    if (codes + unreadable) / len(visible) > _UNREADABLE_SHARE:
        return True
    letters = Counter(_LATIN.findall(text.lower()))
    total = letters.total()
    # Tables of codes and formulas are not running text: spaces and letters must dominate.
    if total < _MIN_LETTERS or total < 0.6 * len(visible):
        return False
    product = sum(count * _LETTERS[letter] for letter, count in letters.items())
    length = math.sqrt(sum(count * count for count in letters.values()))
    expected = math.sqrt(sum(share * share for share in _LETTERS.values()))
    return product / (length * expected) < _MIN_LIKENESS


def ocr_need(page: PageExtractionResult, *, min_chars: int, pictures: bool) -> OcrNeed:
    """What OCR has to add to an extracted page. ``[Image on page 1]`` is not page text."""
    if page.char_count < min_chars:
        return OcrNeed.full
    if is_broken_text(" ".join(block.text for block in page.text_blocks)):
        return OcrNeed.full
    if pictures and page.image_blocks:
        return OcrNeed.pictures
    return OcrNeed.none
