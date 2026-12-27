"""The precision benchmark runs offline and guards the default chunking against regressions."""

from __future__ import annotations

import pytest

from app.core.config import settings
from scripts.rag_precision.corpus import build_corpus
from scripts.rag_precision.evaluate import Config, evaluate
from scripts.rag_precision.search import HashEmbedder
from scripts.rag_precision_benchmark import main

BEFORE = Config("before", "token_recursive", 700, 120, whole_table_chunk=True)
CURRENT = Config(
    "current",
    settings.chunking_strategy,
    settings.chunk_size_tokens,
    settings.chunk_overlap_tokens,
    header=True,
)


@pytest.mark.asyncio
async def test_default_chunking_beats_the_token_windows() -> None:
    docs = build_corpus(2)
    before = await evaluate(BEFORE, docs, HashEmbedder())
    current = await evaluate(CURRENT, docs, HashEmbedder())

    # Every answer is whole in one chunk, and no chunk starts or ends inside a word.
    assert current.whole >= 0.99 and current.broken == 0
    assert current.size_max <= CURRENT.size < before.size_max
    assert current.page >= 0.95
    assert current.context_tokens < 0.6 * before.context_tokens
    assert current.recall["@5"] >= before.recall["@5"]


@pytest.mark.asyncio
async def test_chunks_are_the_same_on_every_run() -> None:
    docs = build_corpus(1)
    first = await evaluate(CURRENT, docs, HashEmbedder())
    second = await evaluate(CURRENT, build_corpus(1), HashEmbedder())
    first.seconds = second.seconds = 0
    assert first == second


def test_command_prints_every_configuration(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--products", "1", "--by-kind"]) == 0
    printed = capsys.readouterr().out
    assert "token windows 700/120" in printed and "current, any word" in printed
    assert "manual-fa" in printed
