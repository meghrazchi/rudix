"""In-memory Qdrant stand-in for the similarity relation tests (R14-06).

Implements the calls ``DocumentVectorRepository`` makes, with real filter semantics (must,
must_not, match value or any), cosine scores, ``query`` by point id (the source point is
excluded, like Qdrant), score threshold and scroll paging. Every search is recorded so a
test can assert that the organization filter was present.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from qdrant_client.http.exceptions import UnexpectedResponse


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def _matches(payload: dict[str, Any], condition: Any) -> bool:
    value = payload.get(condition.key)
    match = condition.match
    if hasattr(match, "any"):
        return value in match.any
    return bool(value == match.value)


def passes(payload: dict[str, Any], query_filter: Any) -> bool:
    if query_filter is None:
        return True
    must = all(_matches(payload, c) for c in (query_filter.must or []))
    must_not = not any(_matches(payload, c) for c in (query_filter.must_not or []))
    return must and must_not


def not_found() -> UnexpectedResponse:
    return UnexpectedResponse(404, "Not Found", b"", None)  # type: ignore[arg-type]


@dataclass
class FakeQdrant:
    collections: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    searches: list[dict[str, Any]] = field(default_factory=list)
    created: list[str] = field(default_factory=list)
    upserts: int = 0

    def add_chunk(
        self, collection: str, pid: str, vector: list[float], payload: dict[str, Any]
    ) -> None:
        self.collections.setdefault(collection, {})[pid] = {"vector": vector, "payload": payload}

    def _points(self, name: str) -> dict[str, dict[str, Any]]:
        if name not in self.collections:
            raise not_found()
        return self.collections[name]

    # --- reads -----------------------------------------------------------------------
    def scroll(
        self,
        *,
        collection_name: str,
        scroll_filter: Any,
        limit: int,
        offset: Any = None,
        with_payload: Any = True,
        with_vectors: bool = False,
    ) -> tuple[list[Any], Any]:
        self.searches.append({"op": "scroll", "filter": scroll_filter})
        items = [
            (pid, p)
            for pid, p in self._points(collection_name).items()
            if passes(p["payload"], scroll_filter)
        ]
        start = int(offset or 0)
        page = items[start : start + limit]
        nxt = start + limit if start + limit < len(items) else None
        return [
            SimpleNamespace(id=pid, payload=p["payload"], vector=p["vector"]) for pid, p in page
        ], nxt

    def retrieve(self, *, collection_name: str, ids: list[str], **_: Any) -> list[Any]:
        points = self._points(collection_name)
        return [SimpleNamespace(id=i, payload=points[i]["payload"]) for i in ids if i in points]

    def _query(self, collection: str, query: str, query_filter: Any, limit: int, thr: Any) -> Any:
        self.searches.append({"op": "query", "filter": query_filter, "collection": collection})
        points = self._points(collection)
        if query not in points:
            raise not_found()
        source = points[query]["vector"]
        scored = [
            (_cosine(source, p["vector"]), pid, p)
            for pid, p in points.items()
            if pid != query and passes(p["payload"], query_filter)
        ]
        scored = sorted((s for s in scored if thr is None or s[0] >= thr), key=lambda s: -s[0])
        return SimpleNamespace(
            points=[
                SimpleNamespace(id=pid, score=s, payload=p["payload"])
                for s, pid, p in scored[:limit]
            ]
        )

    def query_points(
        self,
        *,
        collection_name: str,
        query: str,
        query_filter: Any,
        limit: int,
        score_threshold: Any = None,
        **_: Any,
    ) -> Any:
        return self._query(collection_name, query, query_filter, limit, score_threshold)

    def query_batch_points(self, *, collection_name: str, requests: list[Any]) -> list[Any]:
        return [
            self._query(collection_name, r.query, r.filter, r.limit, r.score_threshold)
            for r in requests
        ]

    # --- writes ----------------------------------------------------------------------
    def collection_exists(self, *, collection_name: str) -> bool:
        return collection_name in self.collections

    def create_collection(self, *, collection_name: str, vectors_config: Any) -> None:
        self.created.append(f"{collection_name}:{vectors_config.size}")
        self.collections[collection_name] = {}

    def create_payload_index(self, **_: Any) -> None:
        return None

    def upsert(self, *, collection_name: str, points: list[Any], wait: bool = True) -> None:
        self.upserts += 1
        store = self._points(collection_name)
        for point in points:
            store[str(point.id)] = {"vector": list(point.vector), "payload": dict(point.payload)}

    def delete(self, *, collection_name: str, points_selector: Any, wait: bool = True) -> None:
        store = self._points(collection_name)
        for pid in [
            pid for pid, p in store.items() if passes(p["payload"], points_selector.filter)
        ]:
            del store[pid]


def quiet_similarity(monkeypatch: Any) -> None:
    """Keep the similarity builders out of tests that are not about them (R14-06)."""
    from app.core.config import settings
    from app.domains.graph.repositories.document_entity_overlap_repository import (
        DocumentEntityOverlapRepository,
    )

    async def no_overlap(self: Any, **_: Any) -> list[Any]:
        return []

    monkeypatch.setattr(settings, "graph_similarity_enabled", False)
    monkeypatch.setattr(DocumentEntityOverlapRepository, "shared_entities", no_overlap)
