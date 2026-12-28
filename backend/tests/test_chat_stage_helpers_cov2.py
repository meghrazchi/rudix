from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.application.chat.pipeline.stages import (
    _embedding,
    _evidence,
    _ledger,
    authorize,
    resolve_config,
)
from app.core.config import settings


def test_rerank_usage_without_diagnostics_records_nothing() -> None:
    recorded: list[Any] = []
    ctx = SimpleNamespace(ledger=SimpleNamespace(record=lambda *a, **k: recorded.append(a)))
    assert _ledger.record_rerank_usage(ctx, None) is None  # type: ignore[arg-type]
    assert recorded == []


@pytest.mark.asyncio
async def test_plan_key_lookup_failure_never_fails_a_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(*_a: Any, **_k: Any) -> str:
        raise RuntimeError("plan store down")

    async def working(*_a: Any, **_k: Any) -> str:
        return "team"

    monkeypatch.setattr(resolve_config, "current_plan_key", broken)
    assert await resolve_config._plan_key(None, uuid4()) is None  # type: ignore[arg-type]
    monkeypatch.setattr(resolve_config, "current_plan_key", working)
    assert await resolve_config._plan_key(None, uuid4()) == "team"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_ocr_downranking_keeps_scores_when_no_document_has_ocr_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_ocr_quality_downranking", True)
    chunk = SimpleNamespace(document_id=uuid4(), similarity_score=0.8)

    async def documents(_db: Any, **_kwargs: Any) -> list[Any]:
        return []

    ctx = SimpleNamespace(
        retrieval=SimpleNamespace(
            retrieved_chunks=[chunk], trust_docs=[], freshness_filter_enabled=False
        ),
        request=SimpleNamespace(organization_id=uuid4()),
        deps=SimpleNamespace(
            ocr_quality_service=SimpleNamespace(build_quality_map=lambda docs: {}),
            document_repository_for_trust=SimpleNamespace(get_documents_by_ids_for_trust=documents),
        ),
    )
    await _evidence.apply_ocr_quality(ctx, None)  # type: ignore[arg-type]
    assert ctx.retrieval.ocr_quality_downranking_enabled is True
    assert ctx.retrieval.ocr_quality_map == {}
    assert ctx.retrieval.retrieved_chunks == [chunk]
    assert chunk.similarity_score == 0.8


@pytest.mark.asyncio
async def test_cancelling_the_waiter_does_not_swallow_the_cancellation() -> None:
    prefetch: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
    ctx = SimpleNamespace(
        deps=SimpleNamespace(query_retrieval_service=object()),
        request=SimpleNamespace(
            organization_id=uuid4(), payload=SimpleNamespace(question="What is the policy?")
        ),
        prefetched_embedding=prefetch,
    )
    embed = _embedding.build_query_embedder(ctx)  # type: ignore[arg-type]
    waiter = asyncio.create_task(embed("What is the policy?"))
    await asyncio.sleep(0.01)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    # the shared prefetch task is not cancelled by a waiter giving up
    assert prefetch.cancelled() is False
    prefetch.cancel()


@pytest.mark.asyncio
async def test_document_access_errors_other_than_not_found_propagate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps: list[tuple[str, str]] = []

    async def emit_step(name: str, _label: str, state: str, **_k: Any) -> None:
        steps.append((name, state))

    @asynccontextmanager
    async def read() -> Any:
        yield object()

    async def ensure_quota(*_a: Any, **_k: Any) -> None:
        return None

    async def denied(**_kwargs: Any) -> list[Any]:
        raise HTTPException(status_code=403, detail="no access to that document")

    monkeypatch.setattr(authorize, "ensure_document_ids_access", denied)
    org = uuid4()
    ctx = SimpleNamespace(
        request=SimpleNamespace(
            organization_id=org,
            transport="http",
            payload=SimpleNamespace(document_ids=[str(uuid4())]),
            principal=SimpleNamespace(organization_id=str(org), user_id=str(uuid4())),
        ),
        deps=SimpleNamespace(ensure_quota=ensure_quota),
        emit_step=emit_step,
        sessions=SimpleNamespace(read=read),
    )
    with pytest.raises(HTTPException) as exc:
        await authorize.AuthorizeStage().run(ctx)  # type: ignore[arg-type]
    assert exc.value.status_code == 403
    assert steps == [("understanding_question", "running")]
