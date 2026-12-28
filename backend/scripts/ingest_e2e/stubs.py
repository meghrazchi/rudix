"""Stubs of the provider, the vector index, and object storage for the benchmark workers."""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
from pathlib import Path
from typing import Any

from scripts.ingest_e2e.config import BenchConfig


class StubEmbeddingProvider:
    """Deterministic vectors after ``embed_latency_ms`` per request (plus a per-text part)."""

    def __init__(self, config: BenchConfig, dimension: int) -> None:
        self._config = config
        self._dimension = dimension

    async def embed(self, request: Any) -> Any:
        from app.domains.ai.providers.protocols import EmbeddingResponse

        config = self._config
        delay = config.embed_latency_ms + config.embed_latency_per_text_ms * len(request.texts)
        await asyncio.sleep(delay / 1000)
        tokens = sum(len(text) // 4 for text in request.texts)
        return EmbeddingResponse(
            vectors=[self._vector(text) for text in request.texts],
            model=request.model,
            prompt_tokens=tokens,
            total_tokens=tokens,
            latency_ms=int(delay),
        )

    def _vector(self, text: str) -> list[float]:
        seed = hashlib.sha256(text.encode()).digest()
        return [(seed[i % 32] + i % 7) / 262.0 for i in range(self._dimension)]


class _Count:
    def __init__(self, count: int) -> None:
        self.count = count


def _match_value(query_filter: Any, key: str) -> str:
    for condition in query_filter.must or []:
        if getattr(condition, "key", None) == key:
            match = condition.match
            return str(getattr(match, "value", None) or match.any[0])
    raise ValueError(f"filter has no {key}")


class StubQdrantClient:
    """Counts point ids per document in files, shared by all worker processes."""

    def __init__(self, config: BenchConfig) -> None:
        self._config = config

    async def _wait(self) -> None:
        await asyncio.sleep(self._config.qdrant_latency_ms / 1000)

    def _path(self, document_id: str) -> Path:
        return self._config.points / document_id

    async def upsert(self, *, points: list[Any], **_: Any) -> None:
        await self._wait()
        with self._path(points[0].payload["document_id"]).open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            handle.write("".join(f"{point.id}\n" for point in points))

    async def scroll(self, **_: Any) -> tuple[list[Any], None]:
        await self._wait()
        return [], None

    async def delete(self, **_: Any) -> None:
        await self._wait()

    async def count(self, *, count_filter: Any, **_: Any) -> _Count:
        await self._wait()
        path = self._path(_match_value(count_filter, "document_id"))
        return _Count(len(set(path.read_text().split())) if path.exists() else 0)


class StubObjectStorage:
    """Object storage as files named by the last segment of the key."""

    def __init__(self, config: BenchConfig) -> None:
        self._objects = config.objects

    def get_object(self, *, Key: str, **_: Any) -> dict[str, Any]:
        return {"Body": (self._objects / Path(Key).name).open("rb")}

    def put_object(self, *, Key: str, Body: bytes, **_: Any) -> dict[str, Any]:
        (self._objects / Path(Key).name).write_bytes(Body)
        return {}
