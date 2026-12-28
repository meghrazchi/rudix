"""Fast lane: one message runs several stages, with the guarantees of one message per stage."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ingestion_chain_support import (
    ALL_STAGES,
    PROFILE,
    ChainHarness,
    WorkerKilled,
    fast_chain,  # noqa: F401  (fixture)
    state,
)
from ingestion_golden_support import (
    ingestion_env,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from test_ingestion_chain import KILL_POINTS, _arm

from app.core.config import settings
from app.domains.documents.services.embedding_service import PermanentEmbeddingError
from app.models.document import DocumentPage
from app.models.enums import DocumentStatus
from app.workers import celery_app as celery_module
from app.workers.ingestion import fast_lane
from app.workers.ingestion.page_workers import run
from app.workers.ingestion.page_workers.pool import PageLost
from app.workers.ingestion.page_workers.process import PageWorkersUnavailable
from app.workers.ingestion.stage_task import StagePlan, continued_stage
from app.workers.ingestion.stages import extract as extract_stage
from app.workers.ingestion.stages.base import StageName
from app.workers.ingestion.store import COMPLETED, RUNNING

GRAPH = ["graph_extract", "graph_relations"]


def _embedding_queue(monkeypatch: pytest.MonkeyPatch, *, separate: bool) -> None:
    processing = settings.celery_queue_documents_processing
    embedding = "documents.embedding" if separate else processing
    routes = dict(celery_module.TASK_ROUTES)
    for stage in ("embed", "index", "finalize"):
        name = f"documents.ingest.{stage}"
        routes[name] = {**routes[name], "queue": embedding}
    monkeypatch.setattr(celery_module, "TASK_ROUTES", routes)


@pytest.mark.parametrize("separate", [False, True])
def test_one_message_runs_every_stage_of_its_queue(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    separate: bool,
) -> None:
    _embedding_queue(monkeypatch, separate=separate)
    env = fast_chain.env
    seeded = env.seed()
    fast_chain.process(seeded, chunking_profile_config=PROFILE)
    assert fast_chain.stages() == ["extract", *(["embed"] if separate else []), *GRAPH]
    final = env.run_async(state(env, seeded))
    assert final["status"] == DocumentStatus.indexed.value and final["claim"] is None
    assert final["completed"] == ALL_STAGES and final["chunk_count"] == 6
    assert final["usage"] == final["audits"] == final["pipeline_runs"] == 1
    assert final["artifacts"] == 0 and env.fakes.qdrant.points == final["point_ids"]


@pytest.mark.parametrize("separate", [False, True])
@pytest.mark.parametrize(("point", "stage"), KILL_POINTS)
def test_a_redelivered_message_resumes_the_stage_it_was_running(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    point: str,
    stage: StageName,
    separate: bool,
) -> None:
    _embedding_queue(monkeypatch, separate=separate)
    env = fast_chain.env
    seeded = env.seed()
    armed = {"on": True}
    _arm(fast_chain, point, armed)
    with pytest.raises(WorkerKilled):
        fast_chain.process(seeded, chunking_profile_config=PROFILE)
    batches_before = len(env.fakes.embeddings.batches)
    # Off now: the redelivery still continues the stage this message holds.
    monkeypatch.setattr(settings, "ingest_fast_lane", False)
    fast_chain.redeliver(fast_chain.messages[-1])

    final = env.run_async(state(env, seeded))
    assert final["status"] == DocumentStatus.indexed.value and final["claim"] is None
    assert final["completed"] == ALL_STAGES and len(final["runs"]) == 1
    assert final["usage"] == final["audits"] == 1 and final["artifacts"] == 0
    assert env.fakes.storage.reads == (2 if point == "extract" else 1)
    embedded = [cid for batch in env.fakes.embeddings.batches for cid in batch]
    assert len(embedded) == len(set(embedded)) == 6
    if stage in (StageName.index, StageName.finalize):
        assert len(env.fakes.embeddings.batches) == batches_before
    assert env.fakes.qdrant.points == final["point_ids"]


def test_a_kill_between_concurrent_embed_batches_leaves_no_duplicates(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Batches that were in flight run again; rows, points, and usage stay single."""
    monkeypatch.setattr(settings, "embedding_max_concurrent_batches", 3)
    env = fast_chain.env
    seeded = env.seed()
    _arm(fast_chain, "embed", {"on": True})
    with pytest.raises(WorkerKilled):
        fast_chain.process(seeded, chunking_profile_config=PROFILE)
    fast_chain.redeliver(fast_chain.messages[-1])
    final = env.run_async(state(env, seeded))
    assert final["status"] == DocumentStatus.indexed.value and final["chunk_count"] == 6
    assert final["usage"] == final["audits"] == 1 and final["artifacts"] == 0
    assert env.fakes.qdrant.points == final["point_ids"] and len(final["point_ids"]) == 6


def test_a_failed_job_names_the_stage_that_failed(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _embedding_queue(monkeypatch, separate=False)
    env = fast_chain.env
    seeded = env.seed()

    def _fail(_: int) -> None:
        raise PermanentEmbeddingError("provider rejected the input")

    env.fakes.embeddings.before_call = _fail
    fast_chain.process(seeded, chunking_profile_config=PROFILE)
    failed = env.run_async(state(env, seeded))
    assert failed["status"] == DocumentStatus.failed.value
    assert [job[:2] for job in failed["failed_jobs"]] == [
        ("documents.process", {"stage": "embed", "run_id": failed["runs"][0]})
    ]


def test_a_document_with_many_chunks_goes_back_into_the_queue(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _embedding_queue(monkeypatch, separate=False)
    seeded = fast_chain.env.seed()
    fast_chain.process(seeded, chunking_profile_config=PROFILE)
    assert fast_chain.stages() == ["extract", *GRAPH]
    monkeypatch.setattr(settings, "ingest_fast_lane_max_chunks", 5)
    fast_chain.messages.clear()
    other = fast_chain.env.seed()
    fast_chain.process(other, task_id="process-2", chunking_profile_config=PROFILE)
    assert fast_chain.stages() == ["extract", "embed", *GRAPH]


def _continues(following: StageName, **values: Any) -> bool:
    options: dict[str, Any] = {
        "task_name": "documents.ingest.extract",
        "metrics": {},
        "elapsed_seconds": 0.0,
        **values,
    }
    return fast_lane.continues(following, **options)


def test_conditions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_fast_lane", True)
    monkeypatch.setattr(settings, "ingest_clean_engine", "python")
    monkeypatch.setattr(settings, "ingest_chunk_engine", "python")
    assert _continues(StageName.clean_detect) and _continues(StageName.chunk)
    assert _continues(StageName.dlp)
    assert not _continues(StageName.graph_extract, task_name="documents.ingest.finalize")
    assert not _continues(StageName.graph_relations, task_name="documents.graph_extract")
    assert not _continues(StageName.embed, task_name="documents.graph_extract")

    limit = fast_lane._soft_limit("documents.ingest.extract")
    assert not _continues(StageName.dlp, elapsed_seconds=limit / 2)
    assert fast_lane._soft_limit("unknown") == settings.celery_task_default_soft_time_limit
    assert fast_lane._queue("unknown") is None

    for engine in ("rust", "shadow"):
        monkeypatch.setattr(settings, "ingest_clean_engine", engine)
        monkeypatch.setattr(settings, "ingest_chunk_engine", engine)
        assert not _continues(StageName.clean_detect) and not _continues(StageName.chunk)
        assert _continues(StageName.dlp)
    monkeypatch.setattr(settings, "ingest_fast_lane", False)
    assert not _continues(StageName.dlp)


def test_only_the_next_stage_of_a_run_is_continued() -> None:
    def continued(stage: StageName, plan: StagePlan) -> StageName | None:
        return continued_stage(stage, plan, task_name="documents.x", elapsed_seconds=0.0)

    held: dict[str, Any] = {"result": {}, "holds_next": True}
    dlp = [(StageName.dlp, {})]
    assert continued(StageName.clean_detect, StagePlan(dispatch=dlp, **held)) is StageName.dlp
    # A producer that must run again, a finished chain, a superseded run, the last stage.
    assert continued(StageName.embed, StagePlan(dispatch=dlp, **held)) is None
    assert continued(StageName.clean_detect, StagePlan(dispatch=dlp, report=True, **held)) is None
    assert continued(StageName.clean_detect, StagePlan(**held)) is None
    assert continued(StageName.graph_relations, StagePlan(**held)) is None


def test_held_by_message() -> None:
    def held(owner: str, status: str) -> bool:
        row: Any = SimpleNamespace(status=status, owner_task_id=owner)
        return fast_lane.held_by_message({"dlp": row}, "m")

    assert held("m", RUNNING)
    assert not held("other", RUNNING) and not held("m", COMPLETED)
    assert not fast_lane.held_by_message({}, "m")


def test_a_page_that_ends_its_process_twice_is_retried_and_never_empty(
    fast_chain: ChainHarness,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stage fails as transient; the retry stores every page. Before, the page was
    stored without text and the document was indexed."""
    env = fast_chain.env
    scan = Path(__file__).parent / "fixtures" / "docproc_corpus" / "files" / "text_en_3p.pdf"
    env.set_content(scan.read_bytes())
    seeded = env.seed(filename="three.pdf", file_type="pdf")
    monkeypatch.setattr(settings, "ingest_page_workers", 2)
    monkeypatch.setattr(settings, "ingest_cpu_budget", 2)
    monkeypatch.setattr(settings, "ingest_pdf_parallel_min_pages", 2)
    monkeypatch.setattr(settings, "ingest_pdf_batch_pages", 1)
    streams: list[Any] = []

    def _pool(stream: Any, *_: Any) -> Any:
        streams.append(stream)
        reason = PageLost(2, "crashed") if len(streams) == 1 else PageWorkersUnavailable("x")

        def _pages() -> Any:
            raise reason
            yield

        return _pages()

    cancels: list[Any] = []
    steps = extract_stage.iterate_cpu

    def _iterate(iterator: Any, *, on_cancel: Any = None) -> Any:
        cancels.append(on_cancel)
        return steps(iterator, on_cancel=on_cancel)

    monkeypatch.setattr(run.ParallelPdfStream, "_pool", _pool)
    monkeypatch.setattr(extract_stage, "iterate_cpu", _iterate)
    fast_chain.process(seeded, chunking_profile_config=PROFILE)

    final = env.run_async(state(env, seeded))
    assert len(streams) == 2 and final["status"] == DocumentStatus.indexed.value
    assert final["failed_jobs"] == [] and final["pipeline_runs"] == 1

    async def _texts() -> list[str]:
        async with env.factory() as session:
            rows = await session.execute(
                select(DocumentPage.text).where(DocumentPage.document_id == seeded.document_id)
            )
            return list(rows.scalars())

    texts = env.run_async(_texts())
    assert len(texts) == 3 and all(text.strip() for text in texts)
    # The stage names itself for the log lines and can end a step in progress.
    assert streams[0]._log_ids == {
        "document_id": str(seeded.document_id),
        "organization_id": str(seeded.organization_id),
        "run_id": final["runs"][0],
    }
    assert cancels == [stream.cancel for stream in streams]
