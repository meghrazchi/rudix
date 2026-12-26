"""Helpers shared by the pinned run tests (R18-04)."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationRun,
    EvaluationRunItem,
)
from app.workers.evaluation.engine.entry import drive
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_repo = EvaluationRepository()


async def _setup(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    questions: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[Env, str, UUID, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session, questions or ["q1", "q2", "q3"], config={"run_engine": "v2", **(config or {})}
    )
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    return env, run_id, org_id, doc_id


async def _run(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _items(session: AsyncSession, run_id: str) -> list[EvaluationRunItem]:
    rows = await session.execute(
        select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == UUID(run_id))
    )
    return list(rows.scalars().all())


async def _questions(session: AsyncSession, run: EvaluationRun) -> dict[str, EvaluationQuestion]:
    rows = await session.execute(
        select(EvaluationQuestion).where(
            EvaluationQuestion.evaluation_set_id == run.evaluation_set_id
        )
    )
    return {q.question: q for q in rows.scalars().all()}


async def _publish(session: AsyncSession, run: EvaluationRun, org_id: UUID) -> None:
    await _repo.publish_evaluation_set(
        session,
        evaluation_set_id=run.evaluation_set_id,
        organization_id=org_id,
        published_by_id=None,
    )
    await session.commit()


async def _start(run_id: str) -> dict[str, Any]:
    return await drive(run_id, request_id=None, organization_id=None, user_id=None)


async def _second_document(db_session: AsyncSession, org_id: UUID) -> Document:
    source = (
        (await db_session.execute(select(Document).where(Document.organization_id == org_id)))
        .scalars()
        .first()
    )
    assert source is not None
    document = Document(
        organization_id=org_id,
        uploaded_by_user_id=source.uploaded_by_user_id,
        filename="other.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4().hex}.pdf",
        status=DocumentStatus.indexed.value,
    )
    db_session.add(document)
    await db_session.commit()
    return document
