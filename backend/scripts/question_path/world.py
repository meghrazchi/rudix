"""One question through the real ``ChatPipeline``: SQLite, stand-ins for every other service.

The stand-ins wait a fixed time, so a step that no longer waits for another one shows in the
clock. No network and no model: the search finds by hashed words, the answer cites the first
passage of the prompt.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import numpy as np
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.util import await_only

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingRequest,
    EmbeddingResponse,
)
from app.domains.chat.services.keyword_retrieval_service import (
    KeywordRetrievalResult,
    KeywordRetrievalService,
    KeywordRetrievedCandidate,
    _extract_exact_match_tokens,
    _has_exact_match,
)
from app.domains.documents.services.embedding_input import embedding_text
from app.domains.prompt_templates.services.prompt_template_service import PromptTemplateService
from app.models.document import Document, DocumentChunk
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from scripts.question_path.corpus import Corpus
from scripts.rag_precision.evaluate import Config, Indexed, index_corpus
from scripts.rag_precision.search import HashEmbedder

_WORD = re.compile(r"\w+")
_UUID = re.compile(r"chunk_id=([0-9a-f-]{36})")
_ANSWER_WORDS = 90


@dataclass(frozen=True)
class Delays:
    """Seconds one call takes. Assumptions about hosted services, not measurements."""

    statement: float = 0.0
    embedding: float = 0.0
    search: float = 0.0
    keyword: float = 0.0
    rerank: float = 0.0
    first_token: float = 0.0
    word: float = 0.0


REALISTIC = Delays(
    statement=0.001,
    embedding=0.18,
    search=0.015,
    keyword=0.02,
    rerank=0.9,
    first_token=0.6,
    word=0.01,
)


def blur_codes(text: str) -> str:
    """Every digit becomes the same one: an embedding model that cannot tell codes apart."""
    return re.sub(r"\d", "0", text)


class Embedder:
    def __init__(self, delays: Delays, *, sees_codes: bool) -> None:
        self._hash = HashEmbedder()
        self._delays = delays
        self._sees_codes = sees_codes
        self.calls = 0

    def vectors(self, texts: Sequence[str], kind: str) -> np.ndarray:
        shown = texts if self._sees_codes else [blur_codes(text) for text in texts]
        return self._hash(shown, kind)

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.calls += 1
        await asyncio.sleep(self._delays.embedding)
        vector = self.vectors(request.texts, "query")[0].tolist()
        return EmbeddingResponse([vector], request.model, 12, 12, 1)


class VectorSearch:
    """The async search client; it applies the filters the pipeline sends."""

    def __init__(self, delays: Delays) -> None:
        self._delays = delays
        self.vectors = np.zeros((0, 0))
        self.payloads: list[dict[str, Any]] = []

    async def query_points(self, *, query: list[float], limit: int, **kwargs: Any) -> Any:
        await asyncio.sleep(self._delays.search)
        allowed = [_matches(kwargs["query_filter"], payload) for payload in self.payloads]
        scores = np.where(allowed, self.vectors @ np.asarray(query), -1.0)
        best = [int(i) for i in (-scores).argsort(kind="stable")[:limit] if scores[i] > -1]
        return SimpleNamespace(
            points=[SimpleNamespace(score=scores[i], payload=self.payloads[i]) for i in best]
        )


def _matches(query_filter: Any, payload: dict[str, Any]) -> bool:
    for condition in query_filter.must or []:
        match = getattr(condition, "match", None)
        if match is None:
            continue
        value = payload.get(condition.key)
        wanted = match.any if hasattr(match, "any") else [match.value]
        if value not in wanted:
            return False
    return all(payload.get(c.key) not in c.match.any for c in query_filter.must_not or [])


def _stems(text: str) -> set[str]:
    return {w if any(map(str.isdigit, w)) else w[:6] for w in _WORD.findall(text.lower())}


_STOP = _stems(
    "a an and are as at by do does for from how i if in is it many much my of on one or that "
    "the to we what when where which who with within have"
)


class KeywordSearch(KeywordRetrievalService):
    """Stands in for the PostgreSQL search: every word of the question must be in the chunk."""

    def __init__(self, delays: Delays) -> None:
        self._delays = delays
        self.items: list[tuple[UUID, Indexed, set[str]]] = []

    async def search_chunks(self, **kwargs: Any) -> KeywordRetrievalResult:
        await asyncio.sleep(self._delays.keyword)
        query: str = kwargs["query"]
        wanted = _stems(query) - _STOP
        allowed = kwargs["document_ids"]
        tokens = _extract_exact_match_tokens(query)
        found = [
            KeywordRetrievedCandidate(
                item.doc.id,
                item.id,
                item.doc.filename,
                item.page_number,
                item.text,
                item.section_path,
                1.0,
                exact_match_hit=bool(tokens) and _has_exact_match(item.text, None, tokens),
            )
            for organization, item, words in self.items
            if organization == kwargs["organization_id"]
            and (allowed is None or item.doc.id in allowed)
            and wanted <= words
        ]
        return KeywordRetrievalResult(found[: kwargs["top_k"]], query.split(), tokens)


@dataclass
class ChatModel:
    """The answer model and the reranker behind a provider."""

    delays: Delays
    enforces_cap: bool = True
    rerank_calls: int = 0
    prompt_chars: int = 0

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.prompt_chars += len(request.prompt)
        self.rerank_calls += 1
        await asyncio.sleep(self.delays.rerank)
        keys = [ln[5:] for ln in request.prompt.splitlines() if ln.startswith("key: ")]
        text = json.dumps(
            {"scores": [{"key": k, "score": 0.9 - i / 50} for i, k in enumerate(keys)]}
        )
        cap = (request.max_tokens or 10_000) * 3
        cut = self.enforces_cap and len(text) > cap
        tokens = (len(text[:cap]) if cut else len(text)) // 3
        return ChatCompletionResponse(
            text[:cap] if cut else text,
            request.model,
            len(request.prompt) // 4,
            tokens,
            len(request.prompt) // 4 + tokens,
            1,
            stop_reason="max_tokens" if cut else "end_turn",
        )

    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        self.prompt_chars += len(request.prompt)
        await asyncio.sleep(self.delays.first_token)
        cited = _UUID.search(request.prompt)
        citations = [{"chunk_id": cited.group(1)}] if cited else []
        yield ChatCompletionChunk('{"answer": "')
        for _ in range(_ANSWER_WORDS):
            await asyncio.sleep(self.delays.word)
            yield ChatCompletionChunk("word ")
        rest = f'end", "not_found": false, "citations": {json.dumps(citations)}}}'
        yield ChatCompletionChunk(
            rest, len(request.prompt) // 4, _ANSWER_WORDS, 0, request.model, "stop"
        )


@dataclass
class World:
    factory: async_sessionmaker[AsyncSession]
    organizations: list[UUID]
    user: UUID
    embedder: Embedder
    model: ChatModel
    chunks: dict[UUID, Indexed] = field(default_factory=dict)
    statements: list[str] = field(default_factory=list)


def count_statements(world: World, engine: Any, delay: float) -> None:
    @event.listens_for(engine.sync_engine, "before_cursor_execute")
    def _before(_c: Any, _cur: Any, statement: str, *_rest: Any) -> None:
        world.statements.append(statement)
        if delay:
            await_only(asyncio.sleep(delay))


async def load(
    factory: async_sessionmaker[AsyncSession],
    corpus: Corpus,
    *,
    delays: Delays,
    sees_codes: bool = True,
    enforces_cap: bool = True,
) -> World:
    items = await index_corpus(
        Config(
            "current",
            settings.chunking_strategy,
            settings.chunk_size_tokens,
            settings.chunk_overlap_tokens,
        ),
        corpus.docs,
    )
    organizations = [uuid4(), uuid4()]
    user = uuid4()
    async with factory() as session:
        for number, organization in enumerate(organizations):
            session.add(Organization(id=organization, name=f"Org {number}", slug=f"org-{number}"))
        await session.flush()
        session.add(
            User(id=user, organization_id=organizations[0], external_auth_id="u", email="u@x.test")
        )
        await session.flush()
        role = OrganizationRole.member.value
        session.add(OrganizationMember(organization_id=organizations[0], user_id=user, role=role))
        for doc in corpus.docs:
            session.add(
                Document(
                    id=doc.id,
                    organization_id=organizations[doc.org],
                    uploaded_by_user_id=user,
                    filename=doc.filename,
                    file_type=doc.file_type,
                    storage_bucket="documents",
                    storage_object_key=f"bench/{doc.id}",
                    status="indexed",
                    trust_status="deprecated" if doc.deprecated else "current",
                    superseded_by_document_id=doc.replaced_by,
                )
            )
        await session.flush()
        counts: dict[UUID, int] = {}
        for item in items:
            index = counts[item.doc.id] = counts.get(item.doc.id, -1) + 1
            session.add(
                DocumentChunk(
                    id=item.id,
                    document_id=item.doc.id,
                    organization_id=organizations[item.doc.org],
                    page_number=1,
                    chunk_index=index,
                    text=item.text,
                    token_count=item.tokens,
                    embedding_model="bench",
                    index_version=settings.document_index_version,
                    chunk_type="text",
                )
            )
        await session.flush()
        await PromptTemplateService().ensure_default_templates(
            session, organization_id=organizations[0]
        )
        await session.commit()

    embedder = Embedder(delays, sees_codes=sees_codes)
    search = VectorSearch(delays)
    search.vectors = embedder.vectors(
        [embedding_text(item, filename=item.doc.filename) for item in items], "passage"
    )
    search.payloads = [
        {
            "organization_id": str(organizations[item.doc.org]),
            "document_id": str(item.doc.id),
            "chunk_id": str(item.id),
            "filename": item.doc.filename,
            "page_number": 1,
            "text": item.text,
            "index_version": settings.document_index_version,
        }
        for item in items
    ]
    keywords = KeywordSearch(delays)
    keywords.items = [(organizations[i.doc.org], i, _stems(i.text)) for i in items]
    model = ChatModel(delays, enforces_cap)
    _install(embedder, search, keywords, model)
    return World(factory, organizations, user, embedder, model, {item.id: item for item in items})


def _install(embedder: Any, search: Any, keywords: Any, model: Any) -> None:
    from app.application.chat.pipeline.deps import default_deps

    settings.qdrant_vector_size = 4096
    deps = default_deps
    deps.query_retrieval_service._embedding_provider = embedder
    deps.query_retrieval_service.vector_size = 4096
    deps.keyword_retrieval_service = keywords
    deps.llm_service._provider = model
    default_provider_factory._chat_providers.clear()
    default_provider_factory._chat_providers[settings.llm_default_provider] = model
    default_provider_factory._chat_providers[settings.rerank_default_provider] = model
    qdrant_module.get_async_search_client = lambda: search  # type: ignore[assignment]
