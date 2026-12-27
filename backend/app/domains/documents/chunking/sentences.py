"""Sentence boundaries for the six product languages, without a language model.

A boundary needs a sentence mark, white space, and a next character that is not a lower case
letter. Abbreviations, initials, ordinals ("31. März"), and numbers never end a sentence.
"""

from __future__ import annotations

import re

_MARK = re.compile(
    r"[.!?\u061f\u06d4\u2026]+[\"'\u00bb\u201d\u2019)\]]*\s+|[\u3002\uff01\uff1f]\s*|\n+"
)
_ABBREVIATIONS = frozenset(
    # en, de, es, fr; compared without the final mark, lower case.
    "mr mrs ms dr prof st vs etc e.g i.e no nos fig figs eq sec ch vol pp p art inc ltd co corp "
    "approx dept est jan feb mar apr jun jul aug sep sept oct nov dec "
    "nr z.b d.h u.a bzw ca abs str tel usw inkl zzgl ggf vgl evtl max min hr fr "
    "sr sra ud uds pág núm av aprox "
    "m mme mlle env réf cf".split()
)
_ORDINAL = re.compile(r"^\d{1,2}$")
_INITIAL = re.compile(r"^(?:[^\W\d_]\.)*[^\W\d_]$")


def _ends_sentence(before: str, mark: str, after: str) -> bool:
    if "\n" in mark or mark[0] in "\u3002\uff01\uff1f":
        return True
    if after and after[0].islower():
        return False
    if not mark.startswith(".") or mark.startswith(".."):
        return True
    word = before.rsplit(None, 1)[-1].lstrip("([\"'\u00ab\u201e\u201c").casefold() if before else ""
    return not (word in _ABBREVIATIONS or _ORDINAL.match(word) or _INITIAL.match(word))


def split_sentences(text: str) -> list[str]:
    """The sentences of ``text`` without surrounding white space, in order."""
    sentences: list[str] = []
    start = 0
    for match in _MARK.finditer(text):
        # The last word before the mark is enough, and keeps long paragraphs linear.
        before = text[max(start, match.start() - 40) : match.start()]
        if _ends_sentence(before, match.group(), text[match.end() : match.end() + 1]):
            sentences.append(text[start : match.end()].strip())
            start = match.end()
    sentences.append(text[start:].strip())
    return [sentence for sentence in sentences if sentence]
