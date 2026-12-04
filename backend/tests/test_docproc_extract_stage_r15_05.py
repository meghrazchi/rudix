"""The extract stage on docproc (R15-05): the engine switch's convert/commit split and
permanent errors, the ``/v1/extract`` job, and whole ingestion runs whose PDF extraction
comes from a docproc result (the downstream check: same chunks and page numbers)."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import fitz  # type: ignore[import-untyped]
import httpx
import pytest
from ingestion_golden_support import (  # noqa: F401
    IngestionEnv,
    Seeded,
    ingestion_env,
)
from pydantic import SecretStr
from sqlalchemy import select

from app.clients import factory
from app.clients.docproc_client import (
    CircuitBreaker,
    DocprocClient,
    DocprocError,
    _error_from_response,
)
from app.core.config import settings
from app.domains.documents.extraction.models import page_to_section
from app.domains.documents.extraction.pdf_engine import PdfExtractionStream
from app.models.document import Document, DocumentChunk
from app.models.pipeline import PipelineEvent, PipelineRun
from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.ingestion import engines
from app.workers.ingestion.docproc_extract import extract_manifest_fingerprint
from app.workers.ingestion.engines import EngineStage, RustCall, build_job, sequence_hash
from app.workers.ingestion.errors import DocumentPipelinePermanentError
from app.workers.ingestion.stages import extract as extract_stage

SECRET = "s" * 32
ORG = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
DOC = UUID("5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c")

# --- engine switch: convert / commit / permanent -----------------------------------------


class _Ctx:
    organization_id = ORG
    document_id = DOC

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.recorder = self

    async def emit_stage(self, **kwargs: Any) -> None:
        self.events.append(kwargs)

    def log_stage(self, *_args: Any, **_fields: Any) -> None:
        return None


@pytest.fixture
def switch(monkeypatch: pytest.MonkeyPatch) -> Any:
    state = SimpleNamespace(outcome={"pages": 1}, fallbacks=[], permanents=[], python_runs=0)

    class Client:
        async def __aenter__(self) -> Client:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def run(self, _job: Any, *, max_retries: int | None = None) -> Any:
            if isinstance(state.outcome, BaseException):
                raise state.outcome
            return SimpleNamespace(manifest=state.outcome)

    monkeypatch.setattr(factory, "create_docproc_client", lambda _config: Client())
    monkeypatch.setattr(
        engines, "record_docproc_fallback", lambda s, r: state.fallbacks.append((s, r))
    )
    monkeypatch.setattr(
        engines, "record_docproc_permanent", lambda s, r: state.permanents.append((s, r))
    )
    monkeypatch.setattr(settings, "ingest_pdf_engine", "rust")
    return state


def _job() -> Any:
    document = SimpleNamespace(
        storage_object_key=f"uploads/{ORG}/u/{DOC}.pdf", current_version_id=None
    )
    return build_job(_Ctx(), document, EngineStage.pdf)  # type: ignore[arg-type]


async def _run(state: Any, ctx: _Ctx, **call: Any) -> str:
    async def python() -> str:
        state.python_runs += 1
        return "python"

    return await engines.run_with_engine(
        ctx,  # type: ignore[arg-type]
        EngineStage.pdf,
        python=python,
        rust=lambda: RustCall(job=_job(), **call),
        fingerprint=lambda _r: engines.Fingerprint(),
    )


async def test_a_convert_docproc_error_falls_back_with_its_reason(switch: Any) -> None:
    async def routed(_manifest: dict[str, Any]) -> str:
        raise DocprocError("rotated_page")

    ctx = _Ctx()
    assert await _run(switch, ctx, convert=routed) == "python"
    assert switch.fallbacks == [("pdf", "rotated_page")]
    assert ctx.events[-1]["outputs"]["reason"] == "rotated_page"


async def test_commit_writes_after_convert_and_its_errors_propagate(switch: Any) -> None:
    async def convert(manifest: dict[str, Any]) -> str:
        return f"parsed:{manifest['pages']}"

    async def commit(value: str) -> str:
        return f"{value}:written"

    ctx = _Ctx()
    assert await _run(switch, ctx, convert=convert, commit=commit) == "parsed:1:written"
    assert ctx.events[-1]["outputs"]["outcome"] == "rust"

    async def failing_commit(_value: str) -> str:
        raise RuntimeError("database down")

    with pytest.raises(RuntimeError, match="database down"):
        await _run(switch, _Ctx(), convert=convert, commit=failing_commit)
    # Never a fallback once pages may have been written: Python would write them again.
    assert switch.python_runs == 0 and switch.fallbacks == []


async def test_a_permanent_docproc_error_ends_the_stage(switch: Any) -> None:
    switch.outcome = DocprocError("pdf_encrypted", code="pdf_encrypted", status=422)
    ctx = _Ctx()
    with pytest.raises(DocumentPipelinePermanentError) as caught:
        await _run(switch, ctx, permanent=extract_stage._docproc_permanent)
    assert caught.value.error_details["code"] == "PDF_ENCRYPTED"
    assert switch.python_runs == 0 and switch.fallbacks == []
    assert switch.permanents == [("pdf", "pdf_encrypted")]
    assert ctx.events[-1]["outputs"] == {
        "stage": "pdf",
        "engine": "rust",
        "outcome": "failed",
        "reason": "pdf_encrypted",
    }
    # Any other error, or no hook: the Python path.
    switch.outcome = DocprocError("pdf_malformed")
    assert await _run(switch, _Ctx(), permanent=extract_stage._docproc_permanent) == "python"
    assert await _run(switch, _Ctx()) == "python"
    assert switch.fallbacks == [("pdf", "pdf_malformed"), ("pdf", "pdf_malformed")]
    assert switch.permanents == [("pdf", "pdf_encrypted")]


def test_service_pdf_codes_map_to_their_reasons() -> None:
    for code in ("pdf_encrypted", "pdf_malformed"):
        body = {"error": {"code": code, "message": "fixed", "retryable": False}}
        error = _error_from_response(httpx.Response(422, json=body), attempts=1)
        assert (error.reason, error.code, error.retryable) == (code, code, False)


# --- the /v1/extract job -------------------------------------------------------------------


def test_pdf_job_options_and_wiring(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_pdf_engine", "rust")
    monkeypatch.setattr(settings, "ocr_min_text_chars_per_page", 42)
    ctx: Any = SimpleNamespace(organization_id=ORG, document_id=DOC)
    document = SimpleNamespace(
        storage_object_key=f"uploads/{ORG}/u/d.pdf",
        storage_bucket="documents",
        current_version_id=None,
    )
    sink: Any = object()
    call = extract_stage._pdf_rust_call(ctx, document, sink)
    assert call is not None and call.convert is not None and call.commit is not None
    assert call.job.options["min_chars_per_page"] == 42
    assert call.job.options["max_pages"] == settings.pdf_extraction_max_pages
    assert call.fingerprint is extract_manifest_fingerprint
    assert call.permanent is extract_stage._docproc_permanent
    seen: dict[str, Any] = {}

    async def fake_convert(manifest: dict[str, Any], **kwargs: Any) -> str:
        seen.update(manifest=manifest, **kwargs)
        return "converted"

    async def fake_commit(ctx_: Any, sink_: Any, result: Any) -> str:
        seen.update(committed=(ctx_, sink_, result))
        return "committed"

    monkeypatch.setattr(extract_stage, "convert_extract_manifest", fake_convert)
    monkeypatch.setattr(extract_stage, "_commit_rust", fake_commit)

    async def drive(awaitable: Any) -> Any:
        return await awaitable

    assert asyncio.run(drive(call.convert({"kind": "extract"}))) == "converted"
    assert seen["bucket"] == "documents" and seen["min_chars_per_page"] == 42
    assert seen["result_key"] == call.job.options["result_key"]
    assert asyncio.run(drive(call.commit("converted"))) == "committed"  # type: ignore[arg-type]
    assert seen["committed"] == (ctx, sink, "converted")
    # The legacy (non-advanced) path is not reproduced by docproc: no job.
    monkeypatch.setattr(settings, "feature_enable_advanced_pdf_extraction", False)
    assert extract_stage._pdf_rust_call(ctx, document, sink) is None


# --- whole runs --------------------------------------------------------------------------


@pytest.fixture
def env(ingestion_env: IngestionEnv) -> IngestionEnv:  # noqa: F811
    return ingestion_env


def _two_page_pdf() -> bytes:
    pdf = fitz.open()
    page = pdf.new_page()
    page.insert_text((72, 72), "Native page one explains the expense approval workflow.")
    page.insert_text((72, 110), "Second paragraph covers travel limits and receipts.")
    pdf.new_page()
    data = pdf.tobytes()
    pdf.close()
    return bytes(data)


def _rust_result(pdf: bytes) -> dict[str, Any]:
    """What a docproc at full parity writes: the Python path's pages in the result layout."""
    pages: list[dict[str, Any]] = []
    sections = []
    with PdfExtractionStream(pdf, min_chars_per_page=30, max_pages=500) as stream:
        for page in stream.pages():
            sections.append(page_to_section(page))
            box = lambda b: None if b is None else [b.x0, b.y0, b.x1, b.y1]  # noqa: E731
            pages.append(
                {
                    "page_number": page.page_number,
                    "warning": None,
                    "width": page.page_width,
                    "height": page.page_height,
                    "char_count": page.char_count,
                    "text_coverage_ratio": page.text_coverage_ratio,
                    "image_coverage_ratio": page.image_coverage_ratio,
                    "requires_ocr": page.requires_ocr,
                    "text_blocks": [
                        {"bbox": box(b.bbox), "text": b.text, "reading_order": i}
                        for i, b in enumerate(page.text_blocks)
                    ],
                    "tables": [],
                    "images": [{"bbox": box(i.bbox)} for i in page.image_blocks],
                    "whitespace_candidates": 0,
                    "route": [],
                }
            )
    document = {
        "version": 1,
        "engine": "docproc",
        "page_count": len(pages),
        "max_pages": 500,
        "duration_ms": 3,
        "warnings": [],
        "route": [],
        "pages": pages,
        "source_sha256": hashlib.sha256(pdf).hexdigest(),
        "options_digest": "0" * 16,
    }
    fingerprint = {
        "counts": {
            "pages": len(sections),
            "chars": sum(s.char_count for s in sections),
            "tables": 0,
        },
        "hashes": {
            "page_numbers": sequence_hash(s.page_number for s in sections),
            "text": sequence_hash(s.text for s in sections),
        },
    }
    return {"document": document, "fingerprint": fingerprint}


def _docproc(
    monkeypatch: pytest.MonkeyPatch, pdf: bytes, *, route: list[str], code: str | None = None
) -> list[str]:
    """A docproc answering ``/v1/extract`` (``code``: that error instead) and 501 for the
    rest; the result object lives in a dict the converter reads from."""
    monkeypatch.setattr(settings, "docproc_url", "http://docproc:8091")
    monkeypatch.setattr(settings, "docproc_shared_secret", SecretStr(SECRET))
    monkeypatch.setattr(settings, "ingest_pdf_engine", "rust")
    objects: dict[str, bytes] = {}
    paths: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path != "/v1/extract" or code is not None:
            error = {"code": code or "not_implemented", "message": "fixed", "retryable": False}
            return httpx.Response(422 if code else 501, json={"error": error})
        key = json.loads(request.content)["options"]["result_key"]
        built = _rust_result(pdf)
        raw = json.dumps(built["document"]).encode()
        objects[key] = raw
        manifest = {
            "version": 1,
            "kind": "extract",
            "result_key": key,
            "result_sha256": hashlib.sha256(raw).hexdigest(),
            "result_bytes": len(raw),
            "route": route,
            "pages": [{"page_number": p["page_number"]} for p in built["document"]["pages"]],
            "fingerprint": built["fingerprint"],
        }
        return httpx.Response(
            200,
            json={
                "request_id": json.loads(request.content)["request_id"],
                "operation": "extract",
                "manifest": manifest,
            },
        )

    def create(_config: Any) -> DocprocClient:
        return DocprocClient(
            http=httpx.AsyncClient(
                transport=httpx.MockTransport(handle), base_url="http://docproc:8091"
            ),
            secret=SECRET.encode(),
            token_ttl_seconds=60,
            max_retries=0,
            backoff_seconds=0.0,
            backoff_max_seconds=0.0,
            breaker=CircuitBreaker(threshold=100, reset_seconds=30),
            call_budget_seconds=30.0,
        )

    def read(*, bucket: str, object_key: str) -> bytes:
        return objects[object_key]

    monkeypatch.setattr(factory, "create_docproc_client", create)
    monkeypatch.setattr(
        extract_stage,
        "convert_extract_manifest",
        functools.partial(extract_stage.convert_extract_manifest, read=read),
    )
    return paths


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
        document = await session.get(Document, seeded.document_id)
        assert document is not None
        chunks = (
            await session.execute(
                select(DocumentChunk.chunk_index, DocumentChunk.text, DocumentChunk.page_number)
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
            "snapshot": document.extraction_snapshot,
            "chunks": [tuple(row) for row in chunks],
            "pdf": [(e["outcome"], e.get("reason")) for e in outputs if e["stage"] == "pdf"],
        }


def _run_pdf(env: IngestionEnv, pdf: bytes, task_id: str) -> tuple[Seeded, dict[str, Any]]:
    env.set_content(pdf)
    seeded = env.seed(filename="policy.pdf", file_type="pdf")
    _process(env, seeded, task_id)
    return seeded, env.run_async(_state(env, seeded))


def test_a_docproc_result_indexes_like_the_python_path(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _two_page_pdf()
    _, baseline = _run_pdf(env, pdf, "task-python")
    paths = _docproc(monkeypatch, pdf, route=[])
    _, state = _run_pdf(env, pdf, "task-rust")
    assert state["status"] == "indexed"
    assert state["pdf"] == [("rust", None)]
    # Downstream parity: same chunks, same citation page numbers.
    assert state["chunks"] == baseline["chunks"]
    assert {row[2] for row in state["chunks"]} == {row[2] for row in baseline["chunks"]}
    assert state["snapshot"]["extraction_engine"] == "docproc"
    assert baseline["snapshot"]["extraction_engine"] == "pymupdf"
    assert state["snapshot"]["pages"] == baseline["snapshot"]["pages"]
    assert "/v1/extract" in paths


def test_a_routed_document_is_extracted_by_python(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _two_page_pdf()
    _, baseline = _run_pdf(env, pdf, "task-python")
    _docproc(monkeypatch, pdf, route=["table_low_confidence", "rotated_page"])
    _, state = _run_pdf(env, pdf, "task-routed")
    assert state["pdf"] == [("fallback", "table_low_confidence")]
    assert state["chunks"] == baseline["chunks"]
    assert state["snapshot"]["extraction_engine"] == "pymupdf"


def test_encrypted_and_malformed_answers(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf = _two_page_pdf()
    _docproc(monkeypatch, pdf, route=[], code="pdf_encrypted")
    env.set_content(pdf)
    seeded = env.seed(filename="locked.pdf", file_type="pdf")
    with pytest.raises(PermanentTaskError, match="password-protected"):
        _process(env, seeded, "task-encrypted")
    state = env.run_async(_state(env, seeded))
    assert state["chunks"] == []
    assert state["pdf"] == [("failed", "pdf_encrypted")]
    # Malformed for PDFium: the Python path (which repairs more files) extracts it.
    _docproc(monkeypatch, pdf, route=[], code="pdf_malformed")
    _, state = _run_pdf(env, pdf, "task-malformed")
    assert state["status"] == "indexed"
    assert state["pdf"] == [("fallback", "pdf_malformed")]
