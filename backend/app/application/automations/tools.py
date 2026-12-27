"""The three ways a recipe can use a model or the search (AU-04, AU-07).

Each checks the budget and the lease first and books what it used, also when it fails.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from uuid import UUID

from app.application.automations.classify import classify_passages
from app.application.automations.spending import Spending
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.transports.automation import run_automation_query
from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.recipes.base import Answer, Citation, ModelTools, Passage
from app.domains.automations.schemas.choices import Place
from app.domains.chat.schemas.chat import ChatQueryRequest
from app.domains.chat.services.retrieved_chunk import RetrievedChunk


def _book(spending: Spending, captured: list[ChatContext]) -> None:
    for ctx in captured:
        totals = ctx.ledger.totals()
        spending.add(
            calls=sum(
                max(entry.call_count, 1 if entry.completion_tokens else 0)
                for entry in ctx.ledger.entries
                if entry.stage != "retrieve"
            ),
            input_tokens=totals.prompt_tokens,
            output_tokens=totals.completion_tokens,
            cost_usd=totals.cost_usd,
        )


def _answer(ctx: ChatContext) -> Answer:
    gen = ctx.generation
    citations = tuple(
        Citation(
            index=position,
            document_id=UUID(item.document_id),
            chunk_id=UUID(item.chunk_id),
            filename=item.filename or "",
            page=item.page_number,
            snippet=(item.text_snippet or "")[:500],
        )
        for position, item in enumerate(gen.citations, start=1)
    )
    given = [chunk.document_id for chunk in ctx.retrieval.selected_chunks]
    refused = ctx.config.blocked or ctx.verification.ai_policy_result.blocked
    return Answer(
        text=gen.answer,
        found=not (gen.not_found or refused),
        citations=citations,
        document_ids=tuple(dict.fromkeys([*given, *(c.document_id for c in citations)])),
    )


def _chunk(passage: Passage) -> RetrievedChunk:
    return RetrievedChunk(
        document_id=passage.document_id,
        chunk_id=passage.chunk_id,
        filename=passage.filename,
        page_number=passage.page,
        text=passage.text,
        similarity_score=1.0,
    )


def build_tools(
    *,
    principal: AuthenticatedPrincipal,
    automation_id: UUID,
    run_id: UUID,
    answer_language: str,
    spending: Spending,
    session_factory: Callable[[], Any],
) -> ModelTools:
    async def run(payload: ChatQueryRequest, **options: Any) -> ChatContext:
        await spending.begin()
        captured: list[ChatContext] = []
        try:
            return await run_automation_query(
                principal=principal,
                payload=payload,
                automation_id=automation_id,
                automation_run_id=run_id,
                captured=captured,
                session_factory=session_factory,
                **options,
            )
        finally:
            _book(spending, captured)

    async def ask(
        question: str, *, scope: Place, passages: Sequence[Passage] | None = None
    ) -> Answer:
        payload = ChatQueryRequest.model_validate(
            {
                "question": question,
                "answer_language": answer_language,
                "source_scope": scope.source_scope(),
                "document_ids": [str(document_id) for document_id in scope.document_ids],
                "rerank": passages is None,
            }
        )
        chunks = None if passages is None else [_chunk(passage) for passage in passages]
        return _answer(await run(payload, passages=chunks))

    async def search(query: str, *, document_ids: Sequence[UUID]) -> list[Passage]:
        payload = ChatQueryRequest.model_validate(
            {"question": query, "document_ids": [str(i) for i in document_ids], "rerank": False}
        )
        ctx = await run(payload, search_only=True)
        return [
            Passage(
                document_id=chunk.document_id,
                chunk_id=chunk.chunk_id,
                filename=chunk.filename,
                text=chunk.text,
                page=chunk.page_number,
                score=chunk.similarity_score,
            )
            for chunk in ctx.retrieval.retrieved_chunks
        ]

    async def classify(topic: str, passages: Sequence[Passage]) -> list[bool | None]:
        await spending.begin()
        return await classify_passages(
            topic=topic,
            passages=passages,
            principal=principal,
            automation_id=automation_id,
            run_id=run_id,
            spending=spending,
            session_factory=session_factory,
        )

    return ModelTools(ask=ask, search=search, classify=classify)
