"""Chunking strategies: constructor guards, whitespace windows, tiny tails, block parsing."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest

from app.domains.documents.chunking.strategies import _base
from app.domains.documents.chunking.strategies.blocks import (
    BLOCK_CODE,
    BLOCK_HEADING,
    BLOCK_LIST,
    BLOCK_PARAGRAPH,
    BLOCK_TABLE,
    parse_blocks,
)
from app.domains.documents.chunking.strategies.heading_aware import HeadingAwareStrategy
from app.domains.documents.chunking.strategies.page_aware import PageAwareStrategy
from app.domains.documents.chunking.strategies.paragraph_recursive import (
    ParagraphRecursiveStrategy,
)
from app.domains.documents.chunking.strategies.sentence_window import SentenceWindowStrategy
from app.domains.documents.chunking.strategies.token_fixed import TokenFixedStrategy
from app.domains.documents.chunking.strategies.token_recursive import TokenRecursiveStrategy
from app.domains.documents.services.text_extraction import ExtractedSection

MODEL = "text-embedding-3-small"
IDX = "v-test"

ALL_STRATEGIES = [
    TokenRecursiveStrategy,
    TokenFixedStrategy,
    PageAwareStrategy,
    ParagraphRecursiveStrategy,
    HeadingAwareStrategy,
    SentenceWindowStrategy,
]
WINDOWED_STRATEGIES = [
    TokenRecursiveStrategy,
    TokenFixedStrategy,
    PageAwareStrategy,
    ParagraphRecursiveStrategy,
]


def _pages(*texts: str) -> list[ExtractedSection]:
    return [
        ExtractedSection(page_number=i + 1, text=t, char_count=len(t)) for i, t in enumerate(texts)
    ]


def _make(cls: Any, size: int, overlap: int, tiny: int | None = None) -> Any:
    return cls(
        chunk_size_tokens=size,
        chunk_overlap_tokens=overlap,
        embedding_model=MODEL,
        index_version=IDX,
        tiny_chunk_min_tokens=tiny,
    )


@pytest.mark.parametrize("cls", ALL_STRATEGIES)
def test_constructor_rejects_overlap_not_smaller_than_size(cls: Any) -> None:
    with pytest.raises(ValueError, match="smaller than chunk_size_tokens"):
        _make(cls, 10, 10)


@pytest.mark.parametrize("cls", ALL_STRATEGIES)
def test_constructor_rejects_non_positive_tiny_threshold(cls: Any) -> None:
    with pytest.raises(ValueError, match="at least 1"):
        _make(cls, 10, 2, tiny=-1)


# ── _base helpers ─────────────────────────────────────────────────────────────


def test_dominant_page_number_and_overlap_tail_empty_inputs() -> None:
    assert _base.dominant_page_number([]) is None
    assert _base.dominant_page_number([(2, 1), (1, 1), (2, 1), (1, 1)]) == 1  # tie: earliest
    units = [_base.TextUnit(1, "a", [1, 2]), _base.TextUnit(1, "b", [3, 4, 5])]
    assert _base.overlap_tail([], 3) == []
    assert _base.overlap_tail(units, 0) == []
    assert _base.overlap_tail(units, 3) == [units[1]]
    assert _base.overlap_tail(units, 99) == units


# ── window strategies ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("cls", WINDOWED_STRATEGIES)
async def test_whitespace_only_windows_are_skipped(cls: Any) -> None:
    text = "alpha" + " " * 600 + "omega"
    strategy = _make(cls, 2, 0)
    chunks = await strategy.chunk(document_id=uuid4(), pages=_pages(text))
    assert chunks, "content around the whitespace run must still be chunked"
    assert all(c.text.strip() for c in chunks)
    joined = " ".join(c.text for c in chunks)
    assert "alpha" in joined and "omega" in joined
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))


@pytest.mark.parametrize("cls", WINDOWED_STRATEGIES)
async def test_tiny_trailing_window_is_dropped_but_first_window_is_kept(cls: Any) -> None:
    text = "one two three four five six seven"
    strategy = _make(cls, 6, 0, tiny=4)
    chunks = await strategy.chunk(document_id=uuid4(), pages=_pages(text))
    assert len(chunks) == 1
    assert chunks[0].text == "one two three four five six"
    assert chunks[0].token_count == 6


@pytest.mark.parametrize("cls", WINDOWED_STRATEGIES)
async def test_blank_pages_yield_no_chunks(cls: Any) -> None:
    strategy = _make(cls, 10, 2)
    assert await strategy.chunk(document_id=uuid4(), pages=_pages("   ", "\n\n")) == []
    assert await strategy.chunk(document_id=uuid4(), pages=[]) == []


# ── heading aware ─────────────────────────────────────────────────────────────


async def test_heading_aware_flushes_overflowing_buffer_without_headings() -> None:
    strategy = _make(HeadingAwareStrategy, 12, 0)
    paragraphs = "\n\n".join(f"Sentence number {n} is here today." for n in range(6))
    chunks = await strategy.chunk(document_id=uuid4(), pages=_pages(paragraphs))
    assert len(chunks) > 1
    assert all(c.token_count <= 12 for c in chunks)
    assert all(c.section_path is None for c in chunks)
    joined = " ".join(c.text for c in chunks)
    assert "number 0" in joined and "number 5" in joined


# ── sentence window ───────────────────────────────────────────────────────────


async def test_sentence_window_flushes_buffer_before_oversized_sentence() -> None:
    strategy = _make(SentenceWindowStrategy, 8, 0, tiny=1)
    long_sentence = "Alpha " + " ".join(f"word{n}" for n in range(30)) + "."
    text = f"Short one. {long_sentence}"
    chunks = await strategy.chunk(document_id=uuid4(), pages=_pages(text))
    assert chunks[0].text == "Short one."
    assert len(chunks) > 2  # the oversized sentence is split token-wise
    assert all(c.token_count <= 8 for c in chunks)


# ── block parser ──────────────────────────────────────────────────────────────


def _types(text: str) -> list[tuple[str, str]]:
    return [(b.block_type, b.text) for b in parse_blocks(1, text)]


def test_blocks_flush_pending_paragraph_before_every_structure() -> None:
    cases = {
        "intro\n```\ncode\n```": [BLOCK_PARAGRAPH, BLOCK_CODE],
        "intro\nTitle\n=====": [BLOCK_PARAGRAPH, BLOCK_HEADING],
        "intro\nTitle\n-----": [BLOCK_PARAGRAPH, BLOCK_HEADING],
        "intro\n## Heading": [BLOCK_PARAGRAPH, BLOCK_HEADING],
        "intro\nPOLICY OVERVIEW": [BLOCK_PARAGRAPH, BLOCK_HEADING],
        "intro\n| a | b |\n| 1 | 2 |": [BLOCK_PARAGRAPH, BLOCK_TABLE],
        "intro\n- item one\n- item two": [BLOCK_PARAGRAPH, BLOCK_LIST],
    }
    for text, expected in cases.items():
        assert [t for t, _ in _types(text)] == expected, text


def test_blocks_unterminated_code_fence_is_flushed_as_code() -> None:
    blocks = parse_blocks(3, "```python\nprint('x')\nstill code")
    assert [b.block_type for b in blocks] == [BLOCK_CODE]
    assert blocks[0].page_number == 3
    assert "still code" in blocks[0].text
