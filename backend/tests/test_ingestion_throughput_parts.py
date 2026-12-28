"""Adaptive embedding limit, duplicate chunk texts, throughput metrics, settings defaults."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]

from app.core import metrics_ingest
from app.core.config import Settings
from app.domains.ai.providers.errors import ProviderQuotaExceededError, ProviderTimeoutError
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse
from app.domains.documents.services.embedding_concurrency import AdaptiveLimit
from app.domains.documents.services.embedding_service import (
    EmbeddingService,
    TransientEmbeddingError,
)
from app.workers.ingestion.stages import embed_reuse
from scripts.ingest_e2e.config import BenchConfig, check_database_url
from scripts.ingest_e2e.report import render_table
from scripts.ingest_e2e.workloads import WORKLOADS, load


def test_defaults() -> None:
    fields = Settings.model_fields
    expected = {
        "embedding_max_concurrent_batches": 4,
        "ingest_page_workers": 4,
        "ingest_cpu_budget": None,
        "ingest_pdf_parallel_min_pages": 64,
        "ingest_pdf_batch_pages": 8,
        "ingest_ocr_page_timeout_seconds": 0,
        "ingest_pdf_page_timeout_seconds": 0,
        "ingest_fast_lane": True,
        "ingest_fast_lane_max_chunks": 96,
        # Unchanged: the Python engines stay the default.
        "ingest_pdf_engine": "python",
        "ingest_ocr_engine": "python",
        "ingest_clean_engine": "python",
        "ingest_chunk_engine": "python",
    }
    assert {name: fields[name].default for name in expected} == expected


# --- AdaptiveLimit --------------------------------------------------------------------


def test_limit_halves_and_recovers() -> None:
    limit = AdaptiveLimit(4)
    limit.limited()
    assert limit.limit == 2
    limit.limited()
    limit.limited()
    assert limit.limit == 1
    limit.succeeded()
    assert limit.limit == 2
    for _ in range(2 + 3 + 4):
        limit.succeeded()
    assert limit.limit == 4
    assert AdaptiveLimit(0).limit == 1


async def test_slots_bound_the_holders_and_serve_waiters_in_order() -> None:
    limit = AdaptiveLimit(2)
    active, peak, order = 0, 0, []

    async def hold(number: int) -> None:
        nonlocal active, peak
        async with limit.slot():
            active += 1
            peak = max(peak, active)
            order.append(number)
            await asyncio.sleep(0.001)
            active -= 1

    await asyncio.gather(*(hold(n) for n in range(7)))
    assert peak == 2 and order == list(range(7)) and limit._active == 0


async def test_a_reduced_limit_applies_to_waiting_requests() -> None:
    limit = AdaptiveLimit(2)
    async with limit.slot():
        async with limit.slot():
            limit.limited()
            waiting = asyncio.create_task(_take(limit))
            await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not waiting.done()
    await waiting


async def _take(limit: AdaptiveLimit) -> None:
    async with limit.slot():
        await asyncio.sleep(0)


async def test_cancelled_waiters_do_not_keep_a_slot() -> None:
    limit = AdaptiveLimit(1)
    async with limit.slot():
        waiting = asyncio.create_task(_take(limit))
        await asyncio.sleep(0)
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert not limit._waiters
        granted, following = (asyncio.create_task(_take(limit)) for _ in range(2))
        await asyncio.sleep(0)
    # ``granted`` got the slot but did not run yet: the cancellation passes it on.
    granted.cancel()
    with pytest.raises(asyncio.CancelledError):
        await granted
    await following
    assert limit._active == 0


async def test_a_waiter_cancelled_as_the_holder_ends_is_only_cancelled() -> None:
    """The holder removes the cancelled waiter before that one runs: no ``ValueError``."""
    limit = AdaptiveLimit(1)
    async with limit.slot():
        waiting = asyncio.create_task(_take(limit))
        await asyncio.sleep(0)
        waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    assert limit._active == 0


async def test_a_finished_waiter_is_passed_over() -> None:
    limit = AdaptiveLimit(1)
    done = asyncio.get_running_loop().create_future()
    done.cancel()
    limit._waiters.append(done)
    limit._wake()
    assert not limit._waiters and limit._active == 0


# --- EmbeddingService -----------------------------------------------------------------


class _Provider:
    def __init__(self, errors: list[Exception]) -> None:
        self.errors = errors
        self.active = self.peak = 0
        self.sent: list[list[str]] = []

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.001)
        self.active -= 1
        if self.errors:
            raise self.errors.pop(0)
        self.sent.append(list(request.texts))
        return EmbeddingResponse(
            vectors=[[float(len(t)), 1.0] for t in request.texts],
            model=request.model,
            prompt_tokens=1,
            total_tokens=1,
            latency_ms=1,
        )


def _service(provider: _Provider, **values: Any) -> EmbeddingService:
    options: dict[str, Any] = {
        "batch_max_items": 1,
        "max_concurrent_batches": 3,
        "retry_base_seconds": 0.001,
        "retry_max_seconds": 0.001,
        **values,
    }
    return EmbeddingService(provider=provider, model_name="m", **options)


def _rows(*texts: str) -> list[Any]:
    return [
        SimpleNamespace(
            id=uuid4(),
            text=text,
            token_count=1,
            index_version="v1",
            embedding_model="m",
            chunk_hash=text,
        )
        for text in texts
    ]


async def test_requests_of_all_documents_share_one_limit() -> None:
    provider = _Provider([])
    service = _service(provider)
    await asyncio.gather(*(service.embed_chunks(chunks=_rows(*"abcde")) for _ in range(3)))
    assert provider.peak == 3 and len(provider.sent) == 15


async def test_only_a_rate_limit_lowers_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    counted: list[int] = []
    monkeypatch.setattr(
        "app.domains.documents.services.embedding_service.record_embedding_rate_limited",
        lambda: counted.append(1),
    )
    service = _service(_Provider([ProviderTimeoutError("slow")]))
    await service.embed_chunks(chunks=_rows("a"))
    assert service.request_limit.limit == 3 and counted == []

    service = _service(_Provider([ProviderQuotaExceededError("busy")]))
    await service.embed_chunks(chunks=_rows("a"))
    assert counted == [1] and service.request_limit.limit == 2  # 3 -> 1, one success -> 2


async def test_the_last_refusal_also_lowers_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    counted: list[int] = []
    monkeypatch.setattr(
        "app.domains.documents.services.embedding_service.record_embedding_rate_limited",
        lambda: counted.append(1),
    )
    service = _service(_Provider([ProviderQuotaExceededError("busy")]), retry_max_attempts=1)
    with pytest.raises(TransientEmbeddingError):
        await service.embed_chunks(chunks=_rows("a"))
    assert counted == [1] and service.request_limit.limit == 1


async def test_a_time_limit_is_not_an_embedding_failure() -> None:
    service = _service(_Provider([SoftTimeLimitExceeded()]))
    with pytest.raises(SoftTimeLimitExceeded):
        await service.embed_chunks(chunks=_rows("a"))


async def test_a_cancellation_is_never_recorded_as_permanent() -> None:
    """Also when the provider client turns the cancellation into its own error."""
    started = asyncio.Event()

    class _Wrapping:
        async def embed(self, _: EmbeddingRequest) -> EmbeddingResponse:
            started.set()
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError as exc:
                raise RuntimeError("connection closed") from exc
            raise AssertionError

    task = asyncio.create_task(_service(_Wrapping()).embed_chunks(chunks=_rows("a", "b")))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# --- Duplicate texts in one batch -------------------------------------------------------


async def test_equal_texts_of_a_batch_are_embedded_once(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = _Provider([])
    service = _service(provider, batch_max_items=10)
    ctx: Any = SimpleNamespace(deps=SimpleNamespace(embedding_service=service))

    async def no_reuse(*_: Any) -> dict[str, list[float]]:
        return {}

    async def embed(_: Any, rows: list[Any]) -> Any:
        return await service.embed_chunks(chunks=rows)

    monkeypatch.setattr(embed_reuse, "_lookup", no_reuse)
    rows = _rows("aa", "b", "aa", "aa")
    document = SimpleNamespace(filename="")
    vectors, result, reused = await embed_reuse.embed_with_reuse(ctx, document, rows, embed)
    assert provider.sent == [["aa", "b"]] and reused == 2
    assert [vectors[row.id][0] for row in rows] == [2.0, 1.0, 2.0, 2.0]
    assert result.total_tokens == 1


# --- Metrics --------------------------------------------------------------------------


def _value(name: str, **labels: str) -> float:
    return metrics_ingest.registry.get_sample_value(name, labels) or 0.0


def test_metrics_count_and_never_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics_ingest, "is_metrics_enabled", lambda: True)
    pages = {"kind": "ocr", "path": "parallel"}
    before = _value("rudix_ingest_pages_total", **pages)
    metrics_ingest.record_ingest_pages("ocr", "parallel", 3)
    metrics_ingest.record_ingest_pages("ocr", "parallel", 0)
    assert _value("rudix_ingest_pages_total", **pages) == before + 3

    limited = _value("rudix_embedding_rate_limited_total")
    metrics_ingest.record_embedding_rate_limited()
    assert _value("rudix_embedding_rate_limited_total") == limited + 1
    monkeypatch.setattr(metrics_ingest, "is_metrics_enabled", lambda: False)
    metrics_ingest.record_embedding_rate_limited()
    assert _value("rudix_embedding_rate_limited_total") == limited + 1

    monkeypatch.setattr(metrics_ingest, "is_metrics_enabled", lambda: True)
    monkeypatch.setattr(metrics_ingest, "INGEST_STAGE_HANDOFFS_TOTAL", None)
    metrics_ingest.record_stage_handoff("dlp", "continued")
    metrics_ingest.record_page_worker_lost("ocr", "crashed")
    lost = {"kind": "ocr", "reason": "crashed"}
    assert _value("rudix_ingest_page_worker_lost_total", **lost) >= 1
    before = _value("rudix_ingest_pages_lost_total", **lost)
    metrics_ingest.record_page_lost("ocr", "crashed")
    assert _value("rudix_ingest_pages_lost_total", **lost) == before + 1


# --- Benchmark harness (the run itself needs PostgreSQL) ---------------------------------


def test_benchmark_refuses_a_database_that_is_not_a_throwaway_one() -> None:
    url = "postgresql+asyncpg://u@127.0.0.1/rudix_bench"
    assert check_database_url(url) == url
    with pytest.raises(ValueError, match="bench"):
        check_database_url("postgresql+asyncpg://u@127.0.0.1/rudix")


def test_benchmark_workloads_and_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert [item.file_type for item in load("txt_small")] == ["txt"]
    assert len(load("burst_small_40")) == 40 and "pdf_scan_48p" in WORKLOADS
    config = BenchConfig(work_dir=str(tmp_path))
    config.prepare()
    monkeypatch.setenv("RUDIX_INGEST_E2E_CONFIG", config.dump())
    assert BenchConfig.from_env() == config and config.events.is_dir()


def test_benchmark_table() -> None:
    row = {
        "latency_mean_s": 1.0,
        "latency_max_s": 2.0,
        "first_indexed_s": 1.0,
        "makespan_s": 2.0,
        "handoff_gap_mean_s": 0.01,
        "statements": 12,
        "peak_tree_mb": 300.0,
        "stages": {"extract": {"wall_s": 0.5, "max_gap_s": 0.02}},
    }
    table = render_table(
        [{"label": "a", "workloads": {"x": row, "y": row}}, {"label": "b", "workloads": {"x": row}}]
    )
    assert table.count("| x |") == 4 and table.count("| y |") == 2 and "0.500" in table
