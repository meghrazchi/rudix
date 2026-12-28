"""Token switches of graph extraction: unlinkable chunks and one combined call."""

from __future__ import annotations

import json
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.core import token_profile
from app.core.config import settings
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.chat.services.aux_llm import AuxRoute
from app.domains.graph.services.entity_extraction_service import EntityExtractionService
from app.domains.graph.services.extraction_routing import ExtractionRoute
from app.domains.graph.services.relation_extraction_service import RelationExtractionService
from app.workers.ingestion import graph as graph_worker

pytestmark = pytest.mark.asyncio

ORG = str(uuid4())
CHUNKS = [(0, "Acme owns Beta."), (1, "Gamma audits."), (2, "Nothing here.")]


class _Provider:
    def __init__(self, *, relations: Any = None) -> None:
        self.relations = relations
        self.requests: list[ChatCompletionRequest] = []

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.requests.append(request)
        found = [int(i) for i in re.findall(r"\[CHUNK (\d+)\]", request.prompt)]
        names = {0: ["Acme", "Beta"], 1: ["Gamma"]}
        body: dict[str, Any] = {
            "entities": [
                {
                    "type": "vendor",
                    "name": name,
                    "original_name": name,
                    "language": "en",
                    "confidence": 0.9,
                    "evidence_span": name,
                    "source_chunk_index": index,
                }
                for index in found
                for name in names.get(index, [])
            ],
            "relations": self.relations if self.relations is not None else [_relation()],
        }
        return ChatCompletionResponse(
            content=json.dumps(body),
            model="m",
            prompt_tokens=10,
            completion_tokens=5,
            total_tokens=15,
            latency_ms=1,
        )

    def chunks_sent(self) -> list[int]:
        return [int(i) for r in self.requests for i in re.findall(r"\[CHUNK (\d+)\]", r.prompt)]


def _relation(target: str = "Beta", index: int = 0) -> dict[str, Any]:
    return {
        "from_entity_name": "Acme",
        "to_entity_name": target,
        "rel_type": "OWNS",
        "confidence": 0.9,
        "evidence_span": "Acme owns Beta",
        "source_chunk_index": index,
    }


def _route(provider: _Provider, model: str = "m") -> ExtractionRoute:
    return ExtractionRoute(
        provider=provider, aux=AuxRoute(provider_key="openai", model_name=model), model=model
    )


async def _entities(provider: _Provider, **kwargs: Any) -> Any:
    options = {"chunks": CHUNKS, "organization_id": ORG, "route": _route(provider), **kwargs}
    return await EntityExtractionService(batch_size=2).extract_from_chunks(**options)


async def _relations(provider: _Provider, names: dict[int, list[str]], **kwargs: Any) -> Any:
    ids = {"acme": uuid4(), "beta": uuid4()}
    options = {"chunks": CHUNKS, "organization_id": ORG, "route": _route(provider), **kwargs}
    return await RelationExtractionService(batch_size=2).extract_from_chunks(
        entity_name_to_id=ids, entity_names_by_chunk=names, **options
    )


async def test_chunks_without_a_pair_of_entities_skip_the_relation_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = {0: ["Acme", "Beta"], 1: ["Gamma", "Gamma"]}
    every = _Provider()
    await _relations(every, names)
    assert every.chunks_sent() == [0, 1, 2]
    monkeypatch.setattr(settings, "graph_extraction_skip_unlinkable_chunks", True)
    linkable = _Provider()
    result = await _relations(linkable, names)
    assert linkable.chunks_sent() == [0]
    assert len(result.relations) == 1
    assert result.total_chunks == 3


async def test_combined_extraction_resolves_the_relations_of_the_entity_call() -> None:
    provider = _Provider(relations=[_relation(), _relation("Unknown"), _relation(index=99)])
    result = await _entities(provider, chunks=CHUNKS[:2], with_relations=True)
    assert len(provider.requests) == 1
    assert "relationships between them" in provider.requests[0].system_message
    ids = {item.name.lower(): item.entity_id for item in result.entities}
    resolved = RelationExtractionService().resolve_combined(
        result.combined_relations, entity_name_to_id=ids, organization_id=ORG
    )
    assert [r.source_chunk_index for r in resolved.relations] == [0, 0]
    assert resolved.skipped_unknown_entity == 1
    assert (resolved.batch_count, resolved.total_chunks, resolved.usage.calls) == (1, 2, 0)


async def test_invalid_combined_relations_keep_the_entities() -> None:
    provider = _Provider(relations=[{"rel_type": "INVENTED"}])
    result = await _entities(provider, with_relations=True)
    assert len(result.entities) == 3
    resolved = RelationExtractionService().resolve_combined(
        result.combined_relations, entity_name_to_id={}
    )
    assert (resolved.relations, resolved.validation_errors) == ([], 2)


async def test_two_pass_extraction_names_no_combined_relations() -> None:
    assert (await _entities(_Provider())).combined_relations is None


async def test_combined_extraction_needs_relations_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(token_profile, "explicit_settings", lambda: frozenset())
    monkeypatch.setattr(settings, "feature_enable_relation_extraction", False)
    with token_profile.token_profile_scope("economy"):
        assert graph_worker.combined_arguments() == {}
        monkeypatch.setattr(settings, "feature_enable_relation_extraction", True)
        assert graph_worker.combined_arguments() == {"with_relations": True}
    assert graph_worker.combined_arguments() == {}


async def test_an_unreadable_profile_keeps_the_deployments() -> None:
    events: list[dict[str, Any]] = []

    @asynccontextmanager
    async def broken() -> Any:
        raise RuntimeError("postgres://user:secret@db")
        yield

    deps = SimpleNamespace(
        SessionLocal=broken, log_document_event=lambda **kwargs: events.append(kwargs)
    )
    assert await graph_worker._organization_profile(deps, uuid4()) is None
    assert events[0]["error_type"] == "RuntimeError"
    assert "secret" not in json.dumps(events)
