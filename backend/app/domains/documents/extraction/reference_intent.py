"""What a sentence says about the document it names: replaced, replaced by, or amended.

One pattern per meaning over the six application languages. "Replaces" is a strong claim: it
can take an old text out of an answer. So the sentence has to be about the document itself
("this guide replaces ...", or no subject at all: "Supersedes: ..."), and the named document
has to follow the verb. "She replaces Tom, who wrote the Project Charter" and "Policy A
replaces Policy B" say nothing about the document they stand in. The text is untrusted: the
result is a label of a relation between two documents, never an instruction.
"""

from __future__ import annotations

import re

REPLACES, REPLACED_BY, AMENDS = "replaces", "replaced_by", "amends"

# The document speaks about itself, or the sentence starts with the verb.
_SELF = (
    r"(?:^[\s\W]*|\b(?:this|th(?:e|is)\s+present|hereby|dies(?:e|er|es)|hiermit|vorliegende[rs]?"
    r"|ce|cet|cette|(?:le|la)\s+présente?|est[ea]|(?:el|la)\s+presente|هذ[اه]|این)\b(?:\s+[\w\-]+){0,5}?\s+)"
)
# Up to three words between the verb and the name: "replaces the former Travel Policy".
_NEAR = r"[\s:]*(?:[^\W\d_]+['\u2019]?\s*){0,3}[\W_]*$"
_REPLACED_BY = re.compile(
    _SELF + r"(?:(?:replaced|superseded)\s+by|(?:ersetzt|abgelöst)\s+durch|remplacée?s?\s+par"
    r"|(?:sustituid|reemplazad)[oa]s?\s+por|استبدل\w*\s+ب\w*)" + _NEAR,
    re.IGNORECASE,
)
# "durch die Richtlinie Reisekosten ersetzt": the verb stands after the name.
_BY = re.compile(_SELF + r"durch" + _NEAR, re.IGNORECASE)
_ENDS_REPLACED = re.compile(r"^\W*(?:\w+\s+){0,4}(?:ersetzt|abgelöst)\b", re.IGNORECASE)
_REPLACES = re.compile(
    _SELF + r"(?:supersed(?:es|ing)|replac(?:es|ing)|ersetzt|löst|(?:annule\s+et\s+)?remplace"
    r"|sustituye|reemplaza|deroga|[يت]حل\b.*\bمحل|بديلة?\s+عن|جایگزین|به\s+جای)\b" + _NEAR,
    re.IGNORECASE,
)
_TAKES_THE_PLACE = re.compile(r"^\W*جایگزین\s+(?:آن|این)")
_AMENDS = re.compile(
    r"\b(?:amend(?:s|ment|ing)?|addendum)\b|\b(?:nachtrag|änderungsvereinbarung|zusatzvereinbarung)\b"
    r"|\bavenant\b|\b(?:adenda|enmienda|otrosí)\b|\bملحق\b|\bالملحق\b|\bيعدل\b"
    r"|\bالحاقیه\b|\bمتمم\b",
    re.IGNORECASE,
)
# "No. 3" and "Nr. 2" do not end a sentence.
_SENTENCE_BREAK = re.compile(r"[!?؟\n]|\.(?=\s+\D)")
_BEFORE, _AFTER = 100, 80


def _sentence(text: str, start: int, end: int) -> tuple[str, str]:
    """The parts of the sentence before and after ``start``..``end``, both capped."""
    before = text[max(0, start - _BEFORE) : start]
    breaks = list(_SENTENCE_BREAK.finditer(before))
    if breaks:
        before = before[breaks[-1].end() :]
    after = text[end : end + _AFTER]
    cut = _SENTENCE_BREAK.search(after)
    return before, after[: cut.start()] if cut else after


def intent_of(text: str, start: int, end: int) -> str | None:
    """What the sentence around a named document says about it, or ``None``."""
    before, after = _sentence(text, start, end)
    if _TAKES_THE_PLACE.search(after):
        return REPLACED_BY
    if _REPLACED_BY.search(before) or (_BY.search(before) and _ENDS_REPLACED.search(after)):
        return REPLACED_BY
    if _REPLACES.search(before):
        return REPLACES
    return AMENDS if _AMENDS.search(f"{before} \u2026 {after}") else None
