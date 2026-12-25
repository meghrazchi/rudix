"""Shared builders of the content detector and data scan tests (1.9.0, R19-05 to R19-07)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.ai_security.content.engine import DetectorSpec
from app.models.ai_content import ContentDetectorKind
from tests.redis_fakes import FakeRedis

LAYOFF_EXAMPLES = [
    "We will reduce the workforce by ten percent in March.",
    "The layoffs affect two hundred roles in operations.",
    "Severance terms for the planned redundancies are attached.",
]
SSN = "123-45-6789"
SSN_TEXT = f"Employee record {SSN}, second record 234-56-7890, third 345-67-8901."


def topic_config(**values: Any) -> dict[str, Any]:
    return {
        "description": "Planned layoffs and workforce reductions at the company",
        "examples": LAYOFF_EXAMPLES,
        **values,
    }


def spec(kind: str = "builtin_pii", **values: Any) -> DetectorSpec:
    config = values.pop("config", None)
    if config is None:
        config = {
            "builtin_pii": {},
            "topic": topic_config(),
            "keywords": {"terms": ["project falcon"], "min_count": 1, "within_words": None},
            "regex": {"pattern": r"CASE-\d{4}", "ignore_case": False},
        }[kind]
    return DetectorSpec(
        id=values.pop("id", uuid4()),
        kind=ContentDetectorKind(kind),
        name=values.pop("name", f"{kind} detector"),
        version=values.pop("version", 1),
        config=config,
        **values,
    )


@dataclass
class RecordedEmbeddings:
    """Vectors recorded for fixed words: a layoff text points along x, a vague one between the
    axes, everything else along y."""

    calls: list[list[str]] = field(default_factory=list)
    error: Exception | None = None

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        if self.error is not None:
            raise self.error
        self.calls.append(list(request.texts))
        return EmbeddingResponse(
            vectors=[self._vector(text) for text in request.texts],
            model=request.model,
            prompt_tokens=10 * len(request.texts),
            total_tokens=10 * len(request.texts),
            latency_ms=1,
        )

    @staticmethod
    def _vector(text: str) -> list[float]:
        lowered = text.lower()
        if "restructuring" in lowered:
            return [0.5, 0.8660254]
        if any(word in lowered for word in ("layoff", "workforce", "redundanc")):
            return [2.0, 0.0]
        return [0.0, 1.0]


@dataclass
class RecordedChat:
    """The utility model: ``reply`` is the raw answer, or a function of the request."""

    reply: Any = '{"about_topic": true}'
    requests: list[Any] = field(default_factory=list)

    async def complete(self, request: Any) -> Any:
        self.requests.append(request)
        if isinstance(self.reply, Exception):
            raise self.reply
        content = self.reply(request) if callable(self.reply) else self.reply
        return SimpleNamespace(content=content, prompt_tokens=50, completion_tokens=5)


class PipelineRedis(FakeRedis):
    """``FakeRedis`` with the plain pipeline the topic cache writes through."""

    def pipeline(self, transaction: bool = True) -> Any:
        redis = self

        class _Pipe:
            def __init__(self) -> None:
                self.commands: list[Callable[[], Any]] = []

            async def __aenter__(self) -> _Pipe:
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            def set(self, key: str, value: str, ex: int) -> None:
                self.commands.append(lambda: redis.set(key, value, ex=ex))

            async def execute(self) -> list[Any]:
                return [await command() for command in self.commands]

        return _Pipe()

    def dump(self) -> str:
        """Every key and string value, for "no text in the cache" checks."""
        return json.dumps(self.keyspace.strings, default=str)


def fake_models(
    monkeypatch: Any, *, embeddings: Any = None, chat: Any = None
) -> tuple[RecordedEmbeddings, RecordedChat]:
    from app.application.ai_security import topic_matching
    from app.domains.chat.services.query_retrieval_service import QueryRetrievalService

    vectors, model = embeddings or RecordedEmbeddings(), chat or RecordedChat()
    monkeypatch.setattr(QueryRetrievalService, "target_embedding_provider", lambda self: vectors)
    monkeypatch.setattr(
        topic_matching.default_provider_factory, "get_chat_provider", lambda *_: model
    )
    topic_matching.forget_references()
    return vectors, model


def stub_ai_restriction(monkeypatch: Any) -> None:
    """For unit tests without a database: no document is restricted, both flags are off."""
    from app.application.ai_security import gate
    from app.domains.documents.services import ai_restriction

    async def all_visible(_: Any, *, organization_id: Any, document_ids: Any) -> set[Any]:
        return set(ai_restriction._uuids(document_ids))

    async def off(*_: Any) -> bool:
        return False

    monkeypatch.setattr(ai_restriction, "visible_document_ids", all_visible)
    monkeypatch.setattr(gate.data_scan, "enabled", off)
    monkeypatch.setattr(gate.inline_guard, "enabled", off)
