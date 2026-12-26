"""Shared fixtures and fakes of the run engine v2 tests (R18-02)."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
from app.domains.chat.services.rerank_service import RerankService
from app.models.evaluation import EvaluationRun
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.workers import evaluation_tasks
from app.workers.evaluation.engine import dispatch as engine_dispatch
from tests.test_evaluation_worker import (
    FakeLLMService,
    _FakeRerankProviderFactory,
    _seed_evaluation_run,
)

__all__ = ["Env", "add_launcher", "make_env", "seed"]


class ScriptedRetrieval:
    """Retrieval fake: ``script[question]`` is a list of errors (or None) used one per call."""

    embedding_model = settings.openai_embedding_model

    def __init__(self, candidate: RetrievedCandidate) -> None:
        self.candidate = candidate
        self.script: dict[str, list[Exception | None]] = {}
        self.calls: Counter[str] = Counter()
        self.on_call: Callable[[str], Any] | None = None

    async def embed_query(self, *, question: str, **_: object) -> tuple[list[float], int]:
        self.calls[question] += 1
        if self.on_call is not None:
            await self.on_call(question)
        steps = self.script.get(question)
        if steps:
            error = steps.pop(0)
            if error is not None:
                raise error
        return [0.01] * settings.qdrant_vector_size, 9

    def retrieve_candidates(self, **_: object) -> list[RetrievedCandidate]:
        return [self.candidate]


@dataclass
class Env:
    session: AsyncSession
    retrieval: ScriptedRetrieval
    enqueued: list[dict[str, Any]] = field(default_factory=list)
    cleanups: list[str] = field(default_factory=list)


async def seed(
    db_session: AsyncSession, questions: list[str], *, config: dict[str, Any] | None = None
) -> tuple[str, UUID, UUID, UUID]:
    run_id, org_id, doc_id, chunk_id = await _seed_evaluation_run(
        db_session, question_texts=questions, selected_document_ids=[]
    )
    # R18-04: the seeded set is a draft (never published); these runs opt in, as earlier
    # releases ran whatever the set held. Pass ``allow_draft: False`` to test the refusal.
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    run.config = {**run.config, "allow_draft": True, **(config or {})}
    await db_session.commit()
    return run_id, org_id, doc_id, chunk_id


async def add_launcher(
    db_session: AsyncSession, org_id: UUID, *, role: str = "admin", active: bool = True
) -> str:
    """A user of the organization that can launch runs (R18-04); returns its id as text."""
    user = User(
        organization_id=org_id,
        external_auth_id=f"launcher-{uuid4().hex[:8]}",
        email=f"launcher-{uuid4().hex[:8]}@example.com",
        is_active=active,
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(OrganizationMember(organization_id=org_id, user_id=user.id, role=role))
    await db_session.commit()
    return str(user.id)


def make_env(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, *, document_id: UUID, chunk_id: UUID
) -> Env:
    factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(evaluation_tasks, "SessionLocal", factory)
    monkeypatch.setattr(evaluation_tasks, "LLMService", FakeLLMService)
    retrieval = ScriptedRetrieval(
        RetrievedCandidate(
            document_id=document_id,
            chunk_id=chunk_id,
            filename="policy.pdf",
            page_number=1,
            text="Employees receive twenty days of annual leave.",
            similarity_score=0.93,
        )
    )
    monkeypatch.setattr(evaluation_tasks, "_query_retrieval_service", retrieval)
    # No provider call leaves the process: rerank and judge fail as with no real key.
    providers = _FakeRerankProviderFactory()
    monkeypatch.setattr(
        evaluation_tasks, "_rerank_service", RerankService(provider_factory=providers)
    )
    monkeypatch.setattr(evaluation_tasks, "default_provider_factory", providers)
    env = Env(session=db_session, retrieval=retrieval)

    async def fake_enqueue(run_id: str, **kwargs: Any) -> None:
        env.enqueued.append({"run_id": run_id, **kwargs})

    monkeypatch.setattr(engine_dispatch, "enqueue_run", fake_enqueue)
    for module in (
        "app.workers.evaluation.engine.entry",
        "app.workers.evaluation.engine.recovery",
    ):
        monkeypatch.setattr(f"{module}.enqueue_run", fake_enqueue)
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    monkeypatch.setattr(settings, "evaluation_item_retry_base_seconds", 0.0)
    monkeypatch.setattr(settings, "evaluation_item_retry_max_seconds", 0.0)
    monkeypatch.setattr(settings, "evaluation_batch_size", 2)
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 1)
    return env
