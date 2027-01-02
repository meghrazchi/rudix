"""Harness of workflow runs: the real registry, executor, and steps, with a fake search and a
recorded model answer. No test calls a provider."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

from agent_tool_loop_grounding_support import _Llm, _llm_result, _PolicyRepository
from agent_tool_loop_support import seed_cited_chunk
from agent_worker_support import AgentWorkerEnv, Seeded
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.agents.schemas import ToolCall
from app.domains.agents.services import AgentRuntime, ToolRegistry, build_default_tool_specs
from app.domains.agents.services.tool_loop_answer import ToolLoopFinalAnswer
from app.domains.agents.services.workflows.reading import DocumentReader
from app.domains.agents.services.workflows.tools import (
    WorkflowToolService,
    register_workflow_handlers,
)
from app.domains.chat.services.grounded_generation import GroundedAnswerGenerator
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
from app.domains.chat.services.source_markers import SourceMark
from app.domains.documents.repositories.documents import DocumentRepository

DOC_OLD, DOC_NEW = str(uuid4()), str(uuid4())
CHUNK_OLD, CHUNK_NEW = str(uuid4()), str(uuid4())
TEXT_OLD = "The 2024 policy allows remote work on two days a week."
TEXT_NEW = "The 2025 policy allows remote work on three days a week."
HIDDEN = "No conflicts were found."


def marked_answer(*lines: tuple[str, tuple[int, ...]]) -> LLMAnswerResult:
    """A model answer of ``lines``; each names the context blocks behind it."""
    text, marks = "", []
    for line, blocks in lines:
        text += line
        if blocks:
            marks.append(SourceMark(position=len(text), numbers=blocks, line_end=True))
        text += "\n"
    result = _llm_result(text, CHUNK_OLD, CHUNK_NEW)
    return LLMAnswerResult(**{**result.__dict__, "source_marks": tuple(marks)})


def comparison_answer() -> LLMAnswerResult:
    return marked_answer(
        ("## Differences", ()),
        ("- The 2024 policy allows two days a week.", (1,)),
        ("- The 2025 policy allows three days a week.", (2,)),
        ("## In common", ()),
        ("- Both policies allow remote work.", (1, 2)),
        ("## Contradictions", ()),
        (HIDDEN, ()),
    )


def candidate(document_id: str, chunk_id: str, score: float = 0.8) -> RetrievedCandidate:
    return RetrievedCandidate(
        document_id=UUID(document_id),
        chunk_id=UUID(chunk_id),
        filename="Policy.pdf",
        page_number=1,
        text="",
        similarity_score=score,
    )


@dataclass
class FakeSearch:
    """The best passages of every document, by document id."""

    hits: dict[str, list[RetrievedCandidate]]
    questions: list[str] = field(default_factory=list)
    searched: list[tuple[UUID, tuple[str, ...]]] = field(default_factory=list)

    async def embed_and_retrieve(self, **kwargs: Any) -> Any:
        self.questions.append(kwargs["question"])
        found = [hit for hits in self.hits.values() for hit in hits]
        return SimpleNamespace(
            query_vector=[0.1],
            embedding_prompt_tokens=7,
            candidates=sorted(found, key=lambda hit: -hit.similarity_score),
        )

    async def aretrieve_candidates(self, **kwargs: Any) -> list[RetrievedCandidate]:
        ids = [str(item) for item in kwargs["document_ids"]]
        self.searched.append((kwargs["organization_id"], tuple(ids)))
        return [hit for item in ids for hit in self.hits.get(item, [])]


@dataclass
class Workflow:
    llm: _Llm
    search: FakeSearch
    service: WorkflowToolService
    runtime: AgentRuntime


def build_workflow(
    factory: Any,
    *,
    answer: LLMAnswerResult | Exception,
    verifier: Any = None,
    policy: Any = None,
    llm_service: Any = None,
    hits: dict[str, list[RetrievedCandidate]] | None = None,
) -> Workflow:
    """``llm_service`` replaces the canned ``answer``; ``hits`` the two policies."""
    llm = _Llm(answer)
    search = FakeSearch(
        hits
        or {DOC_OLD: [candidate(DOC_OLD, CHUNK_OLD)], DOC_NEW: [candidate(DOC_NEW, CHUNK_NEW, 0.7)]}
    )
    answers = ToolLoopFinalAnswer(
        generator=GroundedAnswerGenerator(
            llm_service=llm_service or llm,  # type: ignore[arg-type]
            grounded_verifier=verifier,
        ),
        policy_repository=_PolicyRepository(policy),  # type: ignore[arg-type]
    )
    service = WorkflowToolService(
        reader=DocumentReader(
            documents=DocumentRepository(),
            retrieval=search,  # type: ignore[arg-type]
            session_factory=factory,
        ),
        answers=answers,
        session_factory=factory,
    )
    registry = ToolRegistry(specs=build_default_tool_specs())

    async def find(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
        del call, principal
        items = [{"document_id": item, "status": "indexed"} for item in (DOC_OLD, DOC_NEW)]
        return {"total": 2, "items": items}

    registry.register_handler(tool_name="search_documents", handler=find)
    register_workflow_handlers(registry=registry, service=service)
    return Workflow(llm, search, service, AgentRuntime(registry=registry))


async def seed_policies(session: AsyncSession, organization_id: UUID, user_id: UUID) -> None:
    for document_id, chunk_id, text in (
        (DOC_OLD, CHUNK_OLD, TEXT_OLD),
        (DOC_NEW, CHUNK_NEW, TEXT_NEW),
    ):
        await seed_cited_chunk(
            session,
            organization_id=organization_id,
            user_id=user_id,
            document_id=document_id,
            chunk_id=chunk_id,
            text=text,
        )


def _sqlite_functions(connection: Any, _record: Any) -> None:
    connection.create_function(
        "to_tsvector", 2, lambda _config, text: text or "", deterministic=True
    )


def allow_text_search(env: AgentWorkerEnv) -> None:
    """SQLite has no ``to_tsvector``; storing a chunk needs one."""
    event.listen(env.engine.sync_engine, "connect", _sqlite_functions)


async def seed_env(env: AgentWorkerEnv, seeded: Seeded) -> None:
    allow_text_search(env)
    async with env.factory() as session:
        await seed_policies(session, seeded.organization_id, seeded.user_id)
        await session.commit()
