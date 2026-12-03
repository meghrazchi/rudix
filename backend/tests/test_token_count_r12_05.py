"""Token counts where the context budget is enforced (R12-05)."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
import tiktoken

from app.core.config import settings
from app.domains.chat.services import token_count
from app.domains.chat.services.context_packer_service import (
    ContextPackerConfig,
    ContextPackerService,
)
from app.domains.chat.services.parent_context_expansion_service import (
    ParentContextExpansionService,
)
from app.domains.chat.services.token_count import count_tokens, truncate_to_tokens

TEXT = "Employees receive twenty days of annual leave, accrued monthly from the start date."


@pytest.fixture(autouse=True)
def _fresh_caches() -> Iterator[None]:
    token_count._encoding.cache_clear()
    token_count._tokenizer_count.cache_clear()
    yield
    token_count._encoding.cache_clear()
    token_count._tokenizer_count.cache_clear()


@pytest.fixture
def tokenizer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_context_token_counter", "tokenizer")


def _cl100k(text: str) -> int:
    return len(tiktoken.get_encoding("cl100k_base").encode(text, disallowed_special=()))


def test_estimate_is_the_default() -> None:
    assert settings.chat_context_token_counter == "estimate"
    assert count_tokens("") == 1
    assert count_tokens("a" * 400) == 100
    assert truncate_to_tokens("abcd efgh", 1) == "abcd"
    assert truncate_to_tokens("short", 100) == "short"
    assert truncate_to_tokens("abcdefgh", 1) == "abcd"


def test_tokenizer_counts_real_tokens(tokenizer: None) -> None:
    assert count_tokens(TEXT) == _cl100k(TEXT)
    assert count_tokens("a" * 400) != 100
    assert count_tokens("") == 1


def test_tokenizer_counts_are_cached(tokenizer: None) -> None:
    count_tokens(TEXT)
    count_tokens(TEXT)
    info = token_count._tokenizer_count.cache_info()
    assert (info.hits, info.misses) == (1, 1)


def test_tokenizer_truncates_at_a_word_boundary(tokenizer: None) -> None:
    truncated = truncate_to_tokens(TEXT, 5)
    assert TEXT.startswith(truncated)
    assert _cl100k(truncated) <= 5
    assert not truncated.endswith(" ")
    assert truncate_to_tokens(TEXT, 1000) == TEXT
    # One long word: no boundary to cut at, the token head is kept.
    assert truncate_to_tokens("x" * 200, 2) == tiktoken.get_encoding("cl100k_base").decode(
        tiktoken.get_encoding("cl100k_base").encode("x" * 200)[:2]
    )


def test_unloadable_encoding_falls_back_to_the_estimate(
    tokenizer: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unavailable(_name: str) -> None:
        raise OSError("offline")

    monkeypatch.setattr(token_count.tiktoken, "get_encoding", unavailable)
    assert count_tokens("a" * 400) == 100
    assert truncate_to_tokens("abcd efgh", 1) == "abcd"


def test_parent_expansion_budget_uses_the_tokenizer(tokenizer: None) -> None:
    chunk = SimpleNamespace(chunk_id="c", chunk_level=1, parent_text=TEXT)
    result = ParentContextExpansionService().expand(chunks=[chunk], max_tokens_per_chunk=5)
    expanded = result.context_map["c"]
    assert _cl100k(expanded) <= 5
    assert result.tokens_used == _cl100k(expanded)


def test_context_packing_budget_uses_the_tokenizer(tokenizer: None) -> None:
    chunks = [
        SimpleNamespace(
            chunk_id=f"c{index}",
            document_id="d",
            text=TEXT,
            similarity_score=0.9 - index * 0.01,
            rerank_score=None,
            hybrid_score=None,
            keyword_score=None,
        )
        for index in range(3)
    ]
    budget = _cl100k(TEXT) * 2
    result = ContextPackerService().pack(
        chunks=chunks,
        config=ContextPackerConfig(enabled=True, strategy="strict", budget_max_tokens=budget),
    )
    assert len(result.selected) == 2
    assert result.total_estimated_tokens == budget
