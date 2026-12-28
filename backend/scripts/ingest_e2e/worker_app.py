"""The production Celery app with stubbed collaborators, started by the benchmark driver.

    celery -A scripts.ingest_e2e.worker_app:celery_app worker ...

Task code, routing, claims, leases, stage rows, and artifacts are the real ones. Each stage
run appends one JSON line (times, SQL statements, longest event-loop gap) for the driver.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

from sqlalchemy import event
from sqlalchemy.engine import Engine

from app.clients import object_storage_client, qdrant_client
from app.core.config import settings
from app.domains.documents.services.embedding_service import EmbeddingService
from app.workers import document_tasks
from app.workers.celery_app import celery_app
from app.workers.ingestion import stage_task
from scripts.ingest_e2e.broker import use_filesystem_broker
from scripts.ingest_e2e.config import BenchConfig
from scripts.ingest_e2e.stubs import StubEmbeddingProvider, StubObjectStorage, StubQdrantClient

TICK_S = 0.01
_statements = {"count": 0}

config = BenchConfig.from_env()
use_filesystem_broker(celery_app, config)
# A spawned pool process (macOS) gets the app without this module; ``include`` loads it there.
celery_app.conf.include = [*celery_app.conf.include, "scripts.ingest_e2e.worker_app"]
object_storage_client.object_storage_client = StubObjectStorage(config)
_qdrant = StubQdrantClient(config)
qdrant_client.get_async_write_client = lambda: _qdrant  # type: ignore[assignment,return-value]
document_tasks._embedding_service = EmbeddingService(
    provider=StubEmbeddingProvider(config, settings.qdrant_vector_size)  # type: ignore[arg-type]
)
_run_leased = stage_task.run_leased


@event.listens_for(Engine, "before_cursor_execute")
def _count_statement(*_: Any) -> None:
    _statements["count"] += 1


async def _loop_gap(gaps: list[float]) -> None:
    last = time.perf_counter()
    while True:
        await asyncio.sleep(TICK_S)
        now = time.perf_counter()
        gaps.append(now - last)
        last = now


async def _recorded(ctx: Any, stage: Any, leased: Any) -> Any:
    gaps: list[float] = [0.0]
    ticker = asyncio.create_task(_loop_gap(gaps))
    before, started = _statements["count"], time.time()
    try:
        return await _run_leased(ctx, stage, leased)
    finally:
        ended = time.time()
        await asyncio.sleep(0)
        ticker.cancel()
        line = {
            "document_id": ctx.document_id_str,
            "stage": str(stage.name),
            "started": started,
            "ended": ended,
            "statements": _statements["count"] - before,
            "max_loop_gap_s": max(gaps),
        }
        with (config.events / f"{os.getpid()}.jsonl").open("a") as handle:
            handle.write(json.dumps(line) + "\n")


stage_task.run_leased = _recorded
