"""Handlers of the workflow steps. They run through the tool executor like every other tool:
role and organization checks, organization tool rules, budgets, time limit, and safe errors.

They are internal to workflow runs: API only, and neither MCP nor the model of a
``tool_loop`` run is offered them (``LOOP_TOOL_RULES``, ``app/mcp/tool_catalog.py``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import copy
from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.chat.citation_places import with_places
from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.db.session import SessionLocal
from app.domains.agents.schemas import AgentRuntimeMode, ToolCall
from app.domains.agents.services.tool_errors import ToolUnavailableError
from app.domains.agents.services.tool_loop_answer import (
    SOURCE_FINAL_GENERATION,
    ToolLoopFinalAnswer,
    answer_usage,
    final_output,
)
from app.domains.agents.services.tool_loop_evidence import EvidenceChunk
from app.domains.agents.services.tool_registry import ToolRegistry
from app.domains.agents.services.workflows.definitions import (
    WORKFLOWS,
    WorkflowDefinition,
    report_question,
    search_question,
)
from app.domains.agents.services.workflows.plan import (
    CHECK_TOOL,
    DRAFT_TOOL,
    READ_TOOL,
    REPORT_TOOL,
)
from app.domains.agents.services.workflows.reading import DocumentReader
from app.domains.agents.services.workflows.report import build_report
from app.domains.agents.services.workflows.sections import (
    REASON_NO_SOURCE,
    empty_draft,
    split_report,
)
from app.domains.agents.services.workflows.sourced_lines import keep_sourced
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.grounded_generation import (
    GroundedAnswer,
    GroundedAnswerRequest,
    answer_sources,
)
from app.domains.chat.services.llm_service import (
    PermanentLLMServiceError,
    TransientLLMServiceError,
)
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.chat.services.sentence_sources import SourceRange
from app.domains.documents.repositories.documents import DocumentRepository


class WorkflowToolService:
    def __init__(
        self,
        *,
        reader: DocumentReader | None = None,
        answers: ToolLoopFinalAnswer | None = None,
        session_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._session_factory = session_factory or SessionLocal
        self._reader = reader or DocumentReader(
            documents=DocumentRepository(),
            retrieval=QueryRetrievalService(),
            session_factory=self._session_factory,
        )
        self._answers = answers or ToolLoopFinalAnswer()

    async def read_documents(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        reading, tokens = await self._reader.read(
            principal=principal,
            organization_id=_organization(principal),
            question=search_question(str(call.arguments["question"]), _definition(call)),
            document_ids=[UUID(str(item)) for item in call.arguments["document_ids"]],
        )
        cost = tokens / 1_000_000 * settings.openai_embedding_cost_per_million_tokens_usd
        usage = {
            "embedding_prompt_tokens": tokens,
            "total_tokens": tokens,
            "total_cost_usd": cost,
        }
        return {"reading": reading, "debug": {"usage": usage}}

    async def draft_sections(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        """Write the whole report from the passages in one model call."""
        definition = _definition(call)
        base = await self._request(
            call,
            principal,
            chunk_ids=list(_scores(call)),
            question=report_question(str(call.arguments["question"]), definition),
            checked=False,
        )
        try:
            result = await self._answers.generator.generate(base)
        except (TransientLLMServiceError, PermanentLLMServiceError) as failed:
            raise ToolUnavailableError("LLM answer generation failed") from failed
        drafts = (
            [empty_draft(section.key, result.reason) for section in definition.sections]
            if result.not_found
            else split_report(
                definition,
                answer=result.answer,
                ranges=result.source_ranges,
                cited=[str(citation.chunk_id) for citation in result.citations],
            )
        )
        return {"drafts": drafts, "debug": _debug([result])}

    async def check_sources(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        """Hold every section against the passages it cites: what they do not support goes."""
        drafts = list(call.arguments["drafts"])
        written = [draft for draft in drafts if not draft["not_found"]]
        results: list[GroundedAnswer] = []
        if written:
            base = await self._request(
                call,
                principal,
                chunk_ids=list(dict.fromkeys(item for d in written for item in d["chunk_ids"])),
                question=str(call.arguments["question"]),
                checked=True,
            )
            results = await asyncio.gather(*(self._check(base, draft) for draft in written))
            async with self._session_factory() as session:
                for result in results:
                    result.citations = await with_places(
                        session,
                        organization_id=_organization(principal),
                        citations=result.citations,
                    )
        checked = {
            draft["key"]: _section(draft["key"], result)
            for draft, result in zip(written, results, strict=True)
        }
        return {
            "sections": [
                checked.get(draft["key"]) or _empty(draft["key"], draft["reason"])
                for draft in drafts
            ],
            "debug": _debug(results),
        }

    async def _check(self, base: GroundedAnswerRequest, draft: dict[str, Any]) -> GroundedAnswer:
        wanted = set(draft["chunk_ids"])
        request = replace(
            base,
            chunks=[chunk for chunk in base.chunks if chunk.chunk_id in wanted],
            topic_guard=copy(base.topic_guard),
        )
        sources = None
        if draft["ranges"] is not None:
            sources = answer_sources(request.chunks)
            sources.carry(
                draft["body"],
                [
                    SourceRange(item["start"], item["end"], tuple(item["chunk_ids"]))
                    for item in draft["ranges"]
                ],
            )
        return await self._answers.generator.finalize(
            request,
            answer=draft["body"],
            model_citations=[ParsedCitation(chunk_id=item) for item in draft["chunk_ids"]],
            sources=sources,
        )

    async def _request(
        self,
        call: ToolCall,
        principal: AuthenticatedPrincipal,
        *,
        chunk_ids: list[str],
        question: str,
        checked: bool,
    ) -> GroundedAnswerRequest:
        """The passages are loaded again by id, with the access the person has now."""
        scores = _scores(call)
        async with self._session_factory() as session:
            return await self._answers.grounded_request(
                session,
                principal=principal,
                organization_id=_organization(principal),
                question=question,
                wanted=[
                    EvidenceChunk(chunk_id=item, similarity_score=scores.get(item, 0.0))
                    for item in chunk_ids
                ],
                checked=checked,
            )

    async def build_report(
        self, call: ToolCall, principal: AuthenticatedPrincipal
    ) -> dict[str, Any]:
        del principal  # the executor checked it; nothing is loaded here
        return build_report(
            _definition(call),
            sections=list(call.arguments["sections"]),
            reading=dict(call.arguments["reading"]),
        )


def _definition(call: ToolCall) -> WorkflowDefinition:
    return WORKFLOWS[str(call.arguments["workflow_type"])]


def _organization(principal: AuthenticatedPrincipal) -> UUID:
    if principal.organization_id is None:
        raise AuthorizationError("No active organization context for principal")
    return UUID(principal.organization_id)


def _scores(call: ToolCall) -> dict[str, float]:
    """The passages of the reading step, by chunk id, in reading order."""
    return {
        str(item["chunk_id"]): float(item.get("similarity_score") or 0.0)
        for item in call.arguments["reading"].get("passages") or []
    }


def _section(key: str, result: GroundedAnswer) -> dict[str, Any]:
    output = final_output(
        AgentRuntimeMode.answer, result, SOURCE_FINAL_GENERATION, debug=None
    ).output
    if result.not_found:
        return _empty(key, result.reason)
    body, sources, removed = output["response"], output["sentence_sources"], 0
    if sources is not None:
        body, sources, removed = keep_sourced(body, sources)
        if not body:
            return {**_empty(key, REASON_NO_SOURCE), "removed": removed}
    return {
        "key": key,
        "body": body,
        "not_found": False,
        "reason": None,
        "citations": output["citations"],
        "sentence_sources": sources,
        "confidence": output["confidence"],
        "removed": removed,
    }


def _empty(key: str, reason: str | None) -> dict[str, Any]:
    return {
        "key": key,
        "body": "",
        "not_found": True,
        "reason": reason,
        "citations": [],
        "sentence_sources": None,
        "confidence": {},
        "removed": 0,
    }


def _debug(results: list[GroundedAnswer]) -> dict[str, Any]:
    tokens, cost = 0, Decimal("0")
    for result in results:
        used, paid = answer_usage(result)
        tokens += used
        cost += paid
    models = [result.llm_result for result in results if result.llm_result is not None]
    completion = sum(item.completion_tokens for item in models)
    return {
        "llm_model": models[0].model_name if models else None,
        "provider_key": models[0].provider_key if models else None,
        "usage": {
            "llm_prompt_tokens": tokens - completion,
            "llm_completion_tokens": completion,
            "total_tokens": tokens,
            "total_cost_usd": str(cost),
        },
    }


def register_workflow_handlers(
    *, registry: ToolRegistry, service: WorkflowToolService | None = None
) -> None:
    tools = service or WorkflowToolService()
    registry.register_handler(tool_name=READ_TOOL, handler=tools.read_documents)
    registry.register_handler(tool_name=DRAFT_TOOL, handler=tools.draft_sections)
    registry.register_handler(tool_name=CHECK_TOOL, handler=tools.check_sources)
    registry.register_handler(tool_name=REPORT_TOOL, handler=tools.build_report)
