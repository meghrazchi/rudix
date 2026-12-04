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
    token_count.clear_count_cache()
    yield
    token_count._encoding.cache_clear()
    token_count.clear_count_cache()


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


def test_tokenizer_counts_are_cached_by_digest(
    tokenizer: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real_encode = token_count._encode

    def counting_encode(encoding: tiktoken.Encoding, text: str) -> list[int]:
        calls.append(text)
        return real_encode(encoding, text)

    monkeypatch.setattr(token_count, "_encode", counting_encode)
    assert count_tokens(TEXT) == count_tokens(TEXT) == _cl100k(TEXT)
    assert calls == [TEXT]
    # The cache holds digests and counts only, never the text.
    assert all(isinstance(key, bytes) and len(key) == 32 for key in token_count._count_cache)
    assert TEXT not in repr(token_count._count_cache)


def test_tokenizer_count_cache_is_bounded(tokenizer: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_count, "_COUNT_CACHE_SIZE", 2)
    count_tokens("one")
    count_tokens("two")
    count_tokens("one")  # refreshes "one", so "two" is the oldest
    count_tokens("three")
    assert len(token_count._count_cache) == 2
    digests = {token_count.sha256(t.encode()).digest() for t in ("one", "three")}
    assert set(token_count._count_cache) == digests


def test_tokenizer_truncation_never_splits_a_character(tokenizer: None) -> None:
    text = "年次有給休暇は入社日から毎月付与されます。" * 5
    encoding = tiktoken.get_encoding("cl100k_base")
    for budget in range(1, 12):
        truncated = truncate_to_tokens(text, budget)
        assert "\ufffd" not in truncated
        assert text.startswith(truncated)
        assert len(encoding.encode(truncated)) <= budget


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
