"""Find the passages that name the codes of a question (part, invoice, contract, error codes).

An embedding model places "E-4107" and "E-4108" almost at the same spot, so the vector search
returns some passage of the list and not the one asked for. When a question names a code, the
keyword search of the chat looks for exactly that code, next to the embedding call: the
answer waits for nothing. The hits then enter the usual fusion and every later check
(active chunk, citation access, freshness, injection scan).

Only chunks with the code written out count. A code that ``top_k`` or more chunks name (a
standard, a year) does not tell passages apart and is ignored. A question without a code costs
nothing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Final
from uuid import UUID

from app.domains.chat.services.keyword_retrieval_service import (
    KeywordRetrievalResult,
    KeywordRetrievalService,
    KeywordRetrievedCandidate,
)

MAX_CODES: Final = 3
_MIN_LENGTH: Final = 4
_MAX_LENGTH: Final = 64
_MAX_QUESTION_CHARS: Final = 4_000

# ASCII on purpose: a code keeps its ends next to letters of another script.
_TOKEN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]+(?:[-/._#][A-Za-z0-9]+)*(?![A-Za-z0-9])")
_YEAR = re.compile(r"(?:19|20)\d\d")
# "30days", "10th", "100km": an amount, not a name.
_AMOUNT = re.compile(r"\d+[a-z]{1,5}")


def codes_in(question: str) -> list[str]:
    """The first ``MAX_CODES`` different codes of the question, as written."""
    found: dict[str, str] = {}
    for match in _TOKEN.finditer(question[:_MAX_QUESTION_CHARS]):
        token = match.group()
        if (
            _MIN_LENGTH <= len(token) <= _MAX_LENGTH
            and any(char.isdigit() for char in token)
            and not _YEAR.fullmatch(token)
            and not _AMOUNT.fullmatch(token)
        ):
            found.setdefault(token.casefold(), token)
    return list(found.values())[:MAX_CODES]


def names_code(text: str, code: str) -> bool:
    """``code`` stands in ``text`` as a whole: E-410 is not in "E-4107"."""
    pattern = rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


async def search_codes(
    service: KeywordRetrievalService,
    *,
    codes: Sequence[str],
    session: Any,
    organization_id: UUID,
    document_ids: list[UUID] | None,
    top_k: int,
    index_versions: Sequence[str] | None,
    query_language: str | None,
) -> list[KeywordRetrievedCandidate]:
    """Chunks that name one of the codes, the codes taking turns so each one is served."""
    per_code: list[list[KeywordRetrievedCandidate]] = []
    for code in codes:
        result: KeywordRetrievalResult = await service.search_chunks(
            session=session,
            query=code,
            organization_id=organization_id,
            document_ids=document_ids,
            top_k=top_k,
            index_versions=index_versions,
            query_language=query_language,
        )
        hits = [
            replace(candidate, exact_match_hit=True)
            for candidate in result.candidates
            if names_code(f"{candidate.section_path or ''} {candidate.text}", code)
        ]
        if len(hits) < top_k:
            per_code.append(hits)
    merged: dict[UUID, KeywordRetrievedCandidate] = {}
    for turn in range(max(map(len, per_code), default=0)):
        for hits in per_code:
            if turn < len(hits):
                merged.setdefault(hits[turn].chunk_id, hits[turn])
    return list(merged.values())
