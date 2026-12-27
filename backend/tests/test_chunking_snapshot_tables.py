"""The stored chunking snapshot of a document tells how many table chunks it has."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from app.workers.ingestion.stages.chunk_metrics import chunking_snapshot


def _ctx(table_chunks: int) -> Any:
    chunk = {
        "strategy_name": "structured",
        "strategy_version": "1",
        "chunk_size_tokens": 400,
        "chunk_overlap_tokens": 60,
        "embedding_model": "test-model",
        "svc_index_version": "v1",
        "chunk_count": 3,
        "total_chunk_tokens": 90,
        "is_hierarchical": False,
        "table_chunk_count": table_chunks,
    }
    return SimpleNamespace(
        metrics={"chunk": chunk, "extract": {}},
        options=SimpleNamespace(profile_source="default"),
    )


def test_table_chunks_are_counted_only_when_there_are_some() -> None:
    assert chunking_snapshot(_ctx(2), {})["table_chunk_count"] == 2
    assert "table_chunk_count" not in chunking_snapshot(_ctx(0), {})
