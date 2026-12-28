"""Which sentence of the answer rests on which citation, along the verify stage.

``read_source_marks`` runs on the generated text, ``link_answer_sentences`` after the verifier
and the refiner, and ``place_answer_sentences`` on the final text, after the policy checks:
what they remove or blank out keeps no source.
"""

from collections.abc import Sequence

from app.application.chat.pipeline.context import ChatContext
from app.core.logging import log_query_event
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.answer_sources import AnswerSources
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.sentence_sources import (
    SourceRange,
    place_links,
)
from app.domains.chat.services.sentence_support import SourceText


def prompt_blocks(ctx: ChatContext) -> list[SourceText]:
    """The context blocks as the answer prompt shows them (parent text included)."""
    parents = ctx.retrieval.parent_context_map or {}
    return [
        SourceText(str(chunk.chunk_id), parents.get(str(chunk.chunk_id)) or chunk.text)
        for chunk in ctx.retrieval.selected_chunks
    ]


def read_source_marks(
    llm_result: LLMAnswerResult, blocks: Sequence[SourceText]
) -> tuple[AnswerSources | None, list[ParsedCitation]]:
    """The sources of an answer and its citations with the marked blocks added; ``None`` and
    the plain citations when the prompt asked for no markers."""
    if llm_result.source_marks is None:
        return None, llm_result.citations
    sources = AnswerSources(blocks)
    return sources, sources.read_marks(
        llm_result.answer, llm_result.source_marks, llm_result.citations
    )


def link_answer_sentences(ctx: ChatContext) -> None:
    gen = ctx.generation
    if gen.sources is None or gen.not_found:
        return
    verifier = ctx.verification.grounded_verifier_result
    gen.sentence_links = gen.sources.link(
        gen.answer,
        claims=verifier.claims if verifier is not None and verifier.applied else [],
        cited=[str(citation.chunk_id) for citation in gen.citations],
    )
    llm_result = gen.llm_result
    log_query_event(
        event="query.sentence_sources.resolved",
        organization_id=ctx.request.principal.organization_id,
        user_id=ctx.request.principal.user_id,
        job_id=ctx.job_id,
        sentence_count=len(gen.sentence_links),
        linked_count=sum(1 for link in gen.sentence_links if link.chunk_ids),
        marker_count=len(llm_result.source_marks or ()) if llm_result is not None else 0,
    )


def place_answer_sentences(ctx: ChatContext) -> None:
    gen = ctx.generation
    ranges: tuple[SourceRange, ...] | None = ()
    if not gen.not_found and gen.citations:
        links = gen.sentence_links
        ranges = place_links(gen.answer, links) if links is not None else None
    gen.source_ranges = ranges
