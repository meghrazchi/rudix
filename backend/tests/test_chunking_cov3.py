"""Chunking strategies when the tokenizer yields nothing for a unit or only whitespace."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.domains.documents.chunking.strategies.heading_aware import HeadingAwareStrategy
from app.domains.documents.chunking.strategies.page_aware import PageAwareStrategy
from app.domains.documents.chunking.strategies.paragraph_recursive import (
    ParagraphRecursiveStrategy,
)
from app.domains.documents.chunking.strategies.token_fixed import TokenFixedStrategy
from app.domains.documents.chunking.strategies.token_recursive import TokenRecursiveStrategy
from app.domains.documents.services.text_extraction import ExtractedSection

WINDOWED_STRATEGIES = [
    TokenRecursiveStrategy,
    TokenFixedStrategy,
    PageAwareStrategy,
    ParagraphRecursiveStrategy,
]


class _WordEncoding:
    """One token per word. ``ghost`` encodes to nothing; ``blank`` decodes to whitespace."""

    def __init__(self) -> None:
        self.words: list[str] = []

    def encode(self, text: str, *, disallowed_special: Any = ()) -> list[int]:
        ids: list[int] = []
        for word in text.split():
            if word == "ghost":
                continue
            self.words.append(word)
            ids.append(len(self.words) - 1)
        return ids

    def decode(self, tokens: list[int]) -> str:
        return " ".join("  " if self.words[t] == "blank" else self.words[t] for t in tokens)


def _pages(*texts: str) -> list[ExtractedSection]:
    return [
        ExtractedSection(page_number=i + 1, text=t, char_count=len(t)) for i, t in enumerate(texts)
    ]


def _make(cls: Any, size: int) -> Any:
    strategy = cls(
        chunk_size_tokens=size,
        chunk_overlap_tokens=0,
        embedding_model="text-embedding-3-small",
        index_version="v-test",
    )
    strategy._encoding = _WordEncoding()
    return strategy


@pytest.mark.parametrize("cls", WINDOWED_STRATEGIES)
async def test_whitespace_only_final_window_ends_chunking_without_an_empty_chunk(
    cls: Any,
) -> None:
    chunks = await _make(cls, 2).chunk(document_id=uuid4(), pages=_pages("alpha beta blank"))
    assert [c.text for c in chunks] == ["alpha beta"]
    assert [c.chunk_index for c in chunks] == [0]
    assert chunks[0].token_count == 2


async def test_page_aware_skips_a_page_without_tokens_and_keeps_page_numbers() -> None:
    chunks = await _make(PageAwareStrategy, 10).chunk(
        document_id=uuid4(), pages=_pages("alpha", "ghost", "beta")
    )
    assert [(c.page_number, c.text) for c in chunks] == [(1, "alpha"), (3, "beta")]
    assert [c.chunk_index for c in chunks] == [0, 1]
    assert [c.section_path for c in chunks] == ["page:1", "page:3"]


async def test_token_recursive_skips_a_page_without_tokens() -> None:
    chunks = await _make(TokenRecursiveStrategy, 10).chunk(
        document_id=uuid4(), pages=_pages("alpha", "ghost", "beta")
    )
    assert [(c.text, c.token_count) for c in chunks] == [("alpha beta", 2)]


async def test_paragraph_recursive_skips_a_paragraph_without_tokens() -> None:
    chunks = await _make(ParagraphRecursiveStrategy, 10).chunk(
        document_id=uuid4(), pages=_pages("alpha\n\nghost\n\nbeta")
    )
    assert [(c.text, c.token_count) for c in chunks] == [("alpha beta", 2)]


async def test_heading_aware_skips_a_block_without_tokens() -> None:
    chunks = await _make(HeadingAwareStrategy, 10).chunk(
        document_id=uuid4(), pages=_pages("alpha beta\n\nghost\n\ngamma")
    )
    assert [(c.text, c.token_count) for c in chunks] == [("alpha beta\n\ngamma", 3)]
    assert chunks[0].block_type == "paragraph"
