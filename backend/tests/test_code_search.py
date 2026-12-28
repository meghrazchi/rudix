"""Codes named in a question are found literally, and nothing else counts as a hit."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest

from app.domains.chat.services.code_search import codes_in, names_code, search_codes
from app.domains.chat.services.keyword_retrieval_service import (
    KeywordRetrievalResult,
    KeywordRetrievedCandidate,
)


@pytest.mark.parametrize(
    ("question", "codes"),
    [
        ("What does error E-4107 mean?", ["E-4107"]),
        ("Compare INV/2024/0117 with inv/2024/0117 and AB12.", ["INV/2024/0117", "AB12"]),
        ("Pay within 30days in 2024, 100km, 10th, A4", []),
        ("What is the leave policy?", []),
        ("A-1001 B-1002 C-1003 D-1004", ["A-1001", "B-1002", "C-1003"]),
        ("错误E-4107是什么意思", ["E-4107"]),
        ("x1" * 40, []),
    ],
)
def test_codes_in_a_question(question: str, codes: list[str]) -> None:
    assert codes_in(question) == codes


def test_a_code_counts_only_as_a_whole() -> None:
    assert names_code("see e-410.", "E-410")
    assert not names_code("see E-4107", "E-410")
    assert not names_code("see XE-410", "E-410")


def _hit(text: str, *, section: str | None = None, chunk_id: UUID | None = None) -> Any:
    return KeywordRetrievedCandidate(uuid4(), chunk_id or uuid4(), "f.pdf", 1, text, section, 0.5)


class _Service:
    def __init__(self, hits: dict[str, list[Any]]) -> None:
        self.hits = hits
        self.calls: list[dict[str, Any]] = []

    async def search_chunks(self, **kwargs: Any) -> KeywordRetrievalResult:
        self.calls.append(kwargs)
        return KeywordRetrievalResult(self.hits.get(kwargs["query"], []), [], [])


async def _search(service: _Service, *codes: str, top_k: int = 4) -> tuple[list[Any], Any]:
    scope = {"organization_id": uuid4(), "document_ids": [uuid4()], "index_versions": ["v1"]}
    hits = await search_codes(
        service,  # type: ignore[arg-type]
        codes=codes,
        session=object(),
        top_k=top_k,
        query_language="de",
        **scope,
    )
    return hits, scope


async def test_codes_take_turns_and_each_chunk_comes_once() -> None:
    both = uuid4()
    service = _Service(
        {
            "E-1000": [
                _hit("E-1000 a", chunk_id=both),
                _hit("E-1000 b"),
                _hit("E-10001"),
                _hit("E-1000 c"),
            ],
            "E-2000": [_hit("x", section="E-2000"), _hit("E-2000 E-1000", chunk_id=both)],
        }
    )
    hits, scope = await _search(service, "E-1000", "E-2000")
    assert [hit.text for hit in hits] == ["E-1000 a", "x", "E-1000 b", "E-1000 c"]
    assert all(hit.exact_match_hit for hit in hits)
    # Organization, documents, and index version go into every search.
    assert len(service.calls) == 2
    assert all(call.items() >= scope.items() for call in service.calls)


async def test_a_code_in_very_many_chunks_is_ignored() -> None:
    service = _Service({"ISO-9001": [_hit("ISO-9001") for _ in range(4)]})
    assert (await _search(service, "ISO-9001"))[0] == []
    assert (await _search(service))[0] == []
