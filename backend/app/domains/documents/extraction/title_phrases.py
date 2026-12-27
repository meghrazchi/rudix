"""Document titles written in plain prose, without quotes and without "see".

"Our Onboarding Handbook explains the first day" names a document, in any language that
writes capitals. Every capitalized phrase is a possible title, so the caller asks the index
which of them begin like the name of a document (``title_start``) and keeps only those.

Rules against ordinary words: a title has at least two words, and a phrase that opens a
sentence needs a second capitalized word ("Customer service is open" does not name
"Customer Service.pdf"). Scripts without capitals (Arabic, Persian) give no such sign:
their titles are found in quotes, by file name, by number and by link.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from uuid import UUID

from app.domains.documents.extraction.reference_extractor import (
    Mention,
    is_capitalized,
    normalize_title,
)
from app.domains.documents.extraction.reference_intent import intent_of

_MAX_WORDS = 8
_WORD = re.compile(r"[\w&/\-]+(?:[.'\u2019][\w&/\-]+)*")
_GAP = re.compile(r"[ \t]+|[ \t]*\n[ \t]*")
_SENTENCE_START = re.compile(r"(?:^|[.!?:;|\u2022\n])[\s\"'(\[*#\-]*$")


def title_start(title: str) -> str | None:
    """The first two words of a title with at least two, in the form names are compared in."""
    words = normalize_title(title).split()
    return " ".join(words[:2]) if len(words) > 1 else None


def title_phrases(
    text: str, *, page_number: int | None = None, chunk_id: UUID | None = None
) -> Iterator[tuple[str, Mention]]:
    """``(start, mention)`` for every place where a title may begin."""
    words = list(_WORD.finditer(text))
    for at, first in enumerate(words):
        if not is_capitalized(first.group(0)):
            continue
        last = at
        while last + 1 < len(words) and last + 1 - at < _MAX_WORDS:
            if not _GAP.fullmatch(text, words[last].end(), words[last + 1].start()):
                break
            last += 1
        phrase = " ".join(word.group(0) for word in words[at : last + 1])
        start = title_start(phrase)
        if start is None:
            continue
        opens = _SENTENCE_START.search(text[max(0, first.start() - 8) : first.start()])
        # The second word stands for the title: what follows it may be the next clause.
        end = words[min(at + 1, last)].end()
        yield (
            start,
            Mention(
                "name",
                phrase,
                page_number,
                chunk_id,
                intent=intent_of(text, first.start(), end),
                capitals=2 if opens else 1,
            ),
        )
