"""Engine switch wired into the extract, OCR, clean, and chunk stages (R15-03).

Runs the real document task with docproc answering through an ``httpx.MockTransport``:
with every engine on ``rust`` or ``shadow`` a document indexes exactly like the Python path,
including when docproc is down (fallback), and the pipeline run records the outcome.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import fitz  # type: ignore[import-untyped]
import httpx
import pytest
from ingestion_golden_support import (
    IngestionEnv,
    Seeded,
    ingestion_env,  # noqa: F401  (fixture)
)
from pydantic import SecretStr
from sqlalchemy import select

from app.clients import factory
from app.clients.docproc_client import CircuitBreaker, DocprocClient
from app.core.config import settings
from app.domains.documents.chunking.protocol import ChunkPayload
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.ocr_service import OcrDocumentResult, OcrPageResult
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import TextCleaningStats
from app.models.document import Document, DocumentChunk
from app.models.pipeline import PipelineEvent, PipelineRun
from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.ingestion import engines
from app.workers.ingestion.docproc_text import CleanOutcome
from app.workers.ingestion.engines import EngineStage
from app.workers.ingestion.stages import extract as extract_stage
from app.workers.ingestion.stages import ocr as ocr_stage
from app.workers.ingestion.stages.chunk import chunk_fingerprint
from app.workers.ingestion.stages.clean_detect import clean_fingerprint

SECRET = "s" * 32
STAGES = ("ocr", "pdf", "chunk", "clean")


def _two_page_pdf() -> bytes:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Native page one explains the expense approval workflow.")
    pdf.new_page()
    data = pdf.tobytes()
    pdf.close()
    return bytes(data)


def _docproc(monkeypatch: pytest.MonkeyPatch, engine: str, handler: Any) -> list[httpx.Request]:
    requests: list[httpx.Request] = []
    monkeypatch.setattr(settings, "docproc_url", "http://docproc:8091")
    monkeypatch.setattr(settings, "docproc_shared_secret", SecretStr(SECRET))
    for stage in STAGES:
        monkeypatch.setattr(settings, f"ingest_{stage}_engine", engine)
    breaker = CircuitBreaker(threshold=100, reset_seconds=30)

    def record(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    async def no_sleep(_seconds: float) -> None:
        return None

    def create(_config: Any) -> DocprocClient:
        return DocprocClient(
            http=httpx.AsyncClient(
                transport=httpx.MockTransport(record), base_url="http://docproc:8091"
            ),
            secret=SECRET.encode(),
            token_ttl_seconds=60,
            max_retries=1,
            backoff_seconds=0.0,
            backoff_max_seconds=0.0,
            breaker=breaker,
            call_budget_seconds=30.0,
            sleep=no_sleep,
        )

    monkeypatch.setattr(factory, "create_docproc_client", create)
    return requests


def _not_implemented(_request: httpx.Request) -> httpx.Response:
    error = {"code": "not_implemented", "message": "fixed", "retryable": False}
    return httpx.Response(501, json={"error": error})


def _down(_request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused")


def _process(env: IngestionEnv, seeded: Seeded, task_id: str) -> Any:
    return env.run_task(
        document_tasks.process_document,
        seeded.document_id,
        task_id=task_id,
        organization_id=str(seeded.organization_id),
        user_id=str(seeded.user_id),
    )


async def _state(env: IngestionEnv, seeded: Seeded) -> dict[str, Any]:
    async with env.factory() as session:
        document = (
            await session.execute(select(Document).where(Document.id == seeded.document_id))
        ).scalar_one()
        chunks = (
            await session.execute(
                select(DocumentChunk.chunk_index, DocumentChunk.text, DocumentChunk.token_count)
                .where(DocumentChunk.document_id == seeded.document_id)
                .order_by(DocumentChunk.chunk_index)
            )
        ).all()
        outputs = (
            await session.execute(
                select(PipelineEvent.outputs_json)
                .join(PipelineRun, PipelineRun.id == PipelineEvent.pipeline_run_id)
                .where(
                    PipelineRun.document_id == seeded.document_id,
                    PipelineEvent.node_name == "docproc",
                )
                .order_by(PipelineEvent.sequence)
            )
        ).scalars()
        return {
            "status": document.status,
            "chunks": [tuple(row) for row in chunks],
            "docproc": [dict(item) for item in outputs],
        }


@pytest.fixture
def env(
    ingestion_env: IngestionEnv,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> IngestionEnv:
    # docproc runs the earlier strategies; the default one stays on Python.
    monkeypatch.setattr(
        document_tasks, "_chunking_service", ChunkingService(strategy="token_recursive")
    )
    return ingestion_env


def _seed_pdf(env: IngestionEnv) -> Seeded:
    env.set_content(_two_page_pdf())
    return env.seed(filename="scan.pdf", file_type="pdf")


def _baseline(env: IngestionEnv) -> dict[str, Any]:
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-python")
    return env.run_async(_state(env, seeded))


def _outcomes(state: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(e["stage"], e["outcome"], e.get("reason")) for e in state["docproc"]]


def test_python_engines_never_call_docproc(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _docproc(monkeypatch, "python", _not_implemented)
    state = _baseline(env)
    assert state["status"] == "indexed" and state["chunks"]
    assert requests == [] and state["docproc"] == []


@pytest.mark.parametrize("handler", [_not_implemented, _down], ids=["501", "down"])
def test_rust_engines_fall_back_and_index_like_python(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch, handler: Any
) -> None:
    baseline = _baseline(env)
    requests = _docproc(monkeypatch, "rust", handler)
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-rust")
    state = env.run_async(_state(env, seeded))

    assert state["status"] == "indexed"
    assert state["chunks"] == baseline["chunks"]
    reason = "not_implemented" if handler is _not_implemented else "unavailable"
    assert _outcomes(state) == [
        ("pdf", "fallback", reason),
        ("ocr", "fallback", reason),
        ("clean", "fallback", reason),
        ("chunk", "fallback", reason),
    ]
    paths = sorted({r.url.path for r in requests})
    assert paths == ["/v1/chunk", "/v1/extract", "/v1/normalize-scan", "/v1/ocr"]
    # 501 is final; a refused connection is retried once with the same request id.
    assert len(requests) == (4 if handler is _not_implemented else 8)
    bodies = [json.loads(r.content) for r in requests]
    org = str(seeded.organization_id)
    for body in bodies:
        assert body["organization_id"] == org
        assert body["document_id"] == str(seeded.document_id)
        assert body["object_key"].startswith(f"uploads/{org}/")
        # The text stages read the pages they staged, never the upload (R15-06).
        if body["object_key"].endswith("-input.json"):
            assert "/docproc/base/" in body["object_key"]
        assert body["request_id"].startswith(f"{seeded.document_id}.base.")
        assert body["options"]["result_key"].endswith("-rust.json")
    ocr_body = next(b for r, b in zip(requests, bodies, strict=True) if r.url.path == "/v1/ocr")
    assert ocr_body["options"]["pages"] == [2]
    assert ocr_body["options"]["languages"] == "eng"


def test_shadow_engines_keep_python_results(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline = _baseline(env)
    _docproc(monkeypatch, "shadow", _not_implemented)
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-shadow")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == "indexed"
    assert state["chunks"] == baseline["chunks"]
    assert _outcomes(state) == [
        ("pdf", "not_implemented", None),
        ("ocr", "not_implemented", None),
        ("clean", "not_implemented", None),
        ("chunk", "not_implemented", None),
    ]


@pytest.mark.isolation
def test_object_outside_the_organization_is_never_sent(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _docproc(monkeypatch, "rust", _not_implemented)
    other = env.seed()
    seeded = _seed_pdf(env)

    async def point_at_other_org() -> None:
        async with env.factory() as session:
            document = await session.get(Document, seeded.document_id)
            assert document is not None
            document.storage_object_key = f"uploads/{other.organization_id}/x/doc.pdf"
            await session.commit()

    env.run_async(point_at_other_org())
    _process(env, seeded, "task-isolation")
    state = env.run_async(_state(env, seeded))
    assert requests == []
    assert ("pdf", "fallback", "unsupported") in _outcomes(state)


def test_txt_documents_skip_the_pdf_engine(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    requests = _docproc(monkeypatch, "rust", _not_implemented)
    env.set_content(b"Plain text policy about annual leave and travel rules.")
    seeded = env.seed()
    _process(env, seeded, "task-txt")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == "indexed"
    assert sorted(r.url.path for r in requests) == ["/v1/chunk", "/v1/normalize-scan"]
    assert [e["stage"] for e in state["docproc"]] == ["clean", "chunk"]


def test_rust_chunk_fallback_that_yields_no_chunks_fails_permanently(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    _docproc(monkeypatch, "rust", _not_implemented)

    async def no_chunks(**_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(document_tasks._chunking_service, "chunk", no_chunks)
    env.set_content(b"Plain text policy about annual leave and travel rules.")
    seeded = env.seed()
    with pytest.raises(PermanentTaskError, match="cleaned document produced no chunks"):
        _process(env, seeded, "task-empty")
    state = env.run_async(_state(env, seeded))
    assert state["chunks"] == []
    assert ("chunk", "fallback", "not_implemented") in _outcomes(state)


# --- stage fingerprints ----------------------------------------------------------------


def test_stage_fingerprints_are_counts_and_hashes() -> None:
    pages = [
        OcrPageResult(1, "alpha", ["eng"], "completed", confidence=90.0),
        OcrPageResult(2, "", ["eng"], "failed", warning="w"),
    ]
    result = OcrDocumentResult("partial", pages, 5, ["eng"])
    ocr = ocr_stage.ocr_fingerprint(result)
    assert ocr.counts == {"pages": 2, "pages_completed": 1, "pages_failed": 1}
    assert set(ocr.hashes) == {"page_numbers", "statuses", "text"}
    assert "alpha" not in repr(ocr)

    cleaned = [ExtractedSection(1, "abc", 3), ExtractedSection(2, "de", 2)]
    clean = clean_fingerprint(CleanOutcome(cleaned, TextCleaningStats()))
    assert clean.counts == {"pages": 2, "chars": 5, "dlp_findings": 0}
    assert set(clean.hashes) == {"page_numbers", "text", "stats", "language", "dlp"}

    chunk = ChunkPayload(
        document_id=uuid4(),
        page_number=None,
        chunk_index=0,
        text="chunk text",
        token_count=3,
        embedding_model="m",
        index_version="v1",
    )
    prints = chunk_fingerprint([chunk])
    assert prints.counts == {"chunks": 1, "tokens": 3}
    assert set(prints.hashes) == {"text", "token_counts", "page_numbers"}


async def test_page_sink_fingerprint_counts_pages_chars_and_tables() -> None:
    writer_calls: list[Any] = []

    class Writer:
        parts_written = 0

        async def add(self, record: Any, slot: int | None = None) -> None:
            writer_calls.append(record)

    sink = extract_stage._PageSink.__new__(extract_stage._PageSink)
    extract_stage._PageSink.__init__(sink, SimpleNamespace(), defer_ocr_candidates=False)  # type: ignore[arg-type]
    sink.writer = Writer()  # type: ignore[assignment]
    await sink.add(ExtractedSection(1, "hello", 5), {"tables": [{}, {}]})
    await sink.add(ExtractedSection(2, "x", 1), {})
    print_ = sink.fingerprint()
    assert print_.counts == {"pages": 2, "chars": 6, "tables": 2}
    assert len(writer_calls) == 2


def test_pdf_and_ocr_jobs_carry_stage_options(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_pdf_engine", "rust")
    org = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
    ctx: Any = SimpleNamespace(organization_id=org, document_id=uuid4())
    document = SimpleNamespace(storage_object_key=f"uploads/{org}/u/d.pdf", current_version_id=None)
    sink = extract_stage._PageSink(ctx, defer_ocr_candidates=False)
    call = extract_stage._pdf_rust_call(ctx, document, sink)
    assert call is not None and call.convert is not None
    assert call.job.options["max_pages"] == settings.pdf_extraction_max_pages
    assert call.job.request_id.endswith(".pdf.rust")
    foreign = SimpleNamespace(storage_object_key="uploads/other/u/d.pdf", current_version_id=None)
    assert extract_stage._pdf_rust_call(ctx, foreign, sink) is None
    detection = SimpleNamespace(ocr_candidate_pages=[3])
    assert ocr_stage._rust_call(ctx, foreign, detection, "eng") is None
    assert EngineStage.pdf.value == "pdf" and engines.RECORD_NODE == "docproc"
