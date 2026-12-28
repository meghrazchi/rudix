"""docproc text (R15-06): the clean, dlp, and chunk stages on the docproc engine, with the
service emulated by the Python implementation; whole ingestion runs index like Python."""

from __future__ import annotations

import functools
import json
import threading
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from docproc_text_support import (
    CHUNK_KEY,
    DOC,
    ORG,
    PII_TEXT,
    SCAN_KEY,
    SECRET,
    chunk_result,
    chunking_service,
    job_spec,
    scan_result,
)
from ingestion_golden_support import (
    IngestionEnv,
    Seeded,
    ingestion_env,  # noqa: F401  (fixture)
)
from pydantic import SecretStr
from sqlalchemy import select

from app.clients import factory
from app.clients.docproc_client import CircuitBreaker, DocprocClient, DocprocError, DocprocJob
from app.core.config import settings
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.text_extraction import ExtractedSection
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentStatus
from app.models.pipeline import PipelineEvent, PipelineRun
from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.ingestion import docproc_text, engines
from app.workers.ingestion.docproc_text import (
    ChunkJobSpec,
    convert_chunk_manifest,
    convert_scan_manifest,
)
from app.workers.ingestion.engines import EngineStage, Fingerprint, RustCall, run_with_engine
from app.workers.ingestion.stages import chunk as chunk_stage
from app.workers.ingestion.stages import clean_detect as clean_stage
from app.workers.ingestion.stages import dlp as dlp_stage

# --- stage jobs ----------------------------------------------------------------------------


def _ctx() -> Any:
    return SimpleNamespace(organization_id=ORG, document_id=DOC)


def _document(key: str = f"uploads/{ORG}/u/{DOC}.txt") -> Any:
    return SimpleNamespace(storage_object_key=key, current_version_id=None, storage_bucket="b")


async def test_clean_job_stages_the_extract_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_clean_engine", "rust")
    staged: list[Any] = []

    async def fake_stage(pages: Any, **kwargs: Any) -> None:
        staged.append((pages, kwargs))

    monkeypatch.setattr(clean_stage, "stage_input", fake_stage)
    sections = [ExtractedSection(1, "a", 1), ExtractedSection(2, "b", 1)]
    call = clean_stage._rust_call(_ctx(), _document(), sections)
    assert call is not None and call.prepare is not None and call.convert is not None
    assert call.job.object_key == f"uploads/{ORG}/u/{DOC}/docproc/base/clean-rust-input.json"
    assert call.job.options == {"language": True, "dlp": True, "result_key": SCAN_KEY}
    await call.prepare()
    assert staged == [([(1, "a"), (2, "b")], {"bucket": "b", "object_key": call.job.object_key})]
    raw, manifest = scan_result([(1, "a"), (2, "b")])
    monkeypatch.setattr(
        clean_stage,
        "convert_scan_manifest",
        functools.partial(convert_scan_manifest, read=lambda **_k: raw),
    )
    outcome = await call.convert(manifest)
    assert [s.page_number for s in outcome.sections] == [1, 2]


@pytest.mark.isolation
def test_text_jobs_are_never_built_for_another_organizations_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ingest_clean_engine", "rust")
    monkeypatch.setattr(settings, "ingest_chunk_engine", "rust")
    foreign = _document(f"uploads/{DOC}/u/{DOC}.txt")
    sections = [ExtractedSection(1, "a", 1)]
    assert clean_stage._rust_call(_ctx(), foreign, sections) is None
    service = chunking_service(job_spec())
    assert chunk_stage._rust_call(_ctx(), foreign, service, sections) is None


async def test_chunk_job_stages_the_cleaned_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_chunk_engine", "rust")
    staged: list[Any] = []

    async def fake_stage(pages: Any, **kwargs: Any) -> None:
        staged.append((pages, kwargs))

    monkeypatch.setattr(chunk_stage, "stage_input", fake_stage)
    service: Any = chunking_service(job_spec())
    service.last_adaptive_selection = object()
    sections = [ExtractedSection(1, PII_TEXT, len(PII_TEXT))]
    call = chunk_stage._rust_call(_ctx(), _document(), service, sections)
    assert call is not None and call.prepare is not None and call.convert is not None
    assert call.job.options == {**job_spec().options(), "result_key": CHUNK_KEY}
    await call.prepare()
    assert staged == [([(1, PII_TEXT)], {"bucket": "b", "object_key": call.job.object_key})]
    raw, manifest = chunk_result([(1, PII_TEXT)], job_spec())
    monkeypatch.setattr(
        chunk_stage,
        "convert_chunk_manifest",
        functools.partial(convert_chunk_manifest, read=lambda **_k: raw),
    )
    chunks = await call.convert(manifest)
    assert chunks and service.last_adaptive_selection is None
    hierarchical = ChunkingService(strategy="hierarchical")
    assert chunk_stage._rust_call(_ctx(), _document(), hierarchical, sections) is None


# --- engine switch: prepare ----------------------------------------------------------------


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


@pytest.mark.parametrize(
    ("error", "reason"),
    [(DocprocError("stage_input_failed"), "stage_input_failed"), (RuntimeError("x"), "internal")],
)
@pytest.mark.parametrize("engine", ["rust", "shadow"])
async def test_a_failing_prepare_never_calls_docproc(
    monkeypatch: pytest.MonkeyPatch, engine: str, error: Exception, reason: str
) -> None:
    monkeypatch.setattr(settings, "ingest_clean_engine", engine)
    calls: list[Any] = []

    async def call(job: Any, *, max_retries: int | None) -> dict[str, Any]:
        calls.append(job)
        return {}

    monkeypatch.setattr(engines, "_call", call)

    async def prepare() -> None:
        raise error

    async def python() -> str:
        return "python"

    job = DocprocJob(
        operation=EngineStage.clean.operation,
        organization_id=ORG,
        document_id=str(DOC),
        object_key="k",
        prefix="p",
        request_id="r",
    )
    ctx: Any = _Ctx()
    result = await run_with_engine(
        ctx,
        EngineStage.clean,
        python=python,
        rust=lambda: RustCall[str](job=job, prepare=prepare),
        fingerprint=lambda _result: Fingerprint(),
    )
    assert result == "python" and calls == []
    outputs = ctx.events[-1]["outputs"]
    assert outputs["reason" if engine == "rust" else "outcome"] == reason


async def test_the_shadow_python_fingerprint_runs_off_the_event_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Python clean fingerprint may detect the language and scan the whole text for
    DLP, so shadow mode computes it in a worker thread, not on the loop."""
    monkeypatch.setattr(settings, "ingest_clean_engine", "shadow")

    async def call(job: Any, *, max_retries: int | None) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(engines, "_call", call)
    threads: list[int] = []

    def fingerprint(_result: str) -> Fingerprint:
        threads.append(threading.get_ident())
        return Fingerprint()

    async def python() -> str:
        return "python"

    job = DocprocJob(
        operation=EngineStage.clean.operation,
        organization_id=ORG,
        document_id=str(DOC),
        object_key="k",
        prefix="p",
        request_id="r",
    )
    ctx: Any = _Ctx()
    result = await run_with_engine(
        ctx,
        EngineStage.clean,
        python=python,
        rust=lambda: RustCall[str](job=job, fingerprint=lambda _manifest: Fingerprint()),
        fingerprint=fingerprint,
    )
    assert result == "python"
    assert ctx.events[-1]["outputs"]["outcome"] == "match"
    assert threads and threads[0] != threading.get_ident()


# --- whole ingestion runs on the emulated service -------------------------------------------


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


def _docproc(env: IngestionEnv, monkeypatch: pytest.MonkeyPatch, engine: str) -> list[dict]:
    """docproc emulated over the staged inputs the worker wrote to (fake) object storage."""
    monkeypatch.setattr(settings, "docproc_url", "http://docproc:8091")
    monkeypatch.setattr(settings, "docproc_shared_secret", SecretStr(SECRET))
    for stage in ("clean", "chunk"):
        monkeypatch.setattr(settings, f"ingest_{stage}_engine", engine)
    results: dict[str, bytes] = {}
    bodies: list[dict[str, Any]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        staged = json.loads(env.fakes.storage.written[body["object_key"]])
        pages = [(p["page_number"], p["text"]) for p in staged["pages"]]
        options = body["options"]
        key = options["result_key"]
        if request.url.path == "/v1/normalize-scan":
            raw, manifest = scan_result(pages, key)
            operation = "normalize-scan"
        else:
            service = document_tasks._chunking_service
            spec = ChunkJobSpec(
                strategy=options["strategy"],
                chunk_size_tokens=options["chunk_size_tokens"],
                chunk_overlap_tokens=options["chunk_overlap_tokens"],
                min_tokens=options["min_tokens"],
                embedding_model=service.embedding_model,
                index_version=service.index_version,
                encoding=options["encoding"],
            )
            raw, manifest = chunk_result(pages, spec, key)
            operation = "chunk"
        results[key] = raw
        payload = {"request_id": body["request_id"], "operation": operation, "manifest": manifest}
        return httpx.Response(200, json=payload)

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
        return results[object_key]

    monkeypatch.setattr(factory, "create_docproc_client", create)
    monkeypatch.setattr(
        clean_stage,
        "convert_scan_manifest",
        functools.partial(docproc_text.convert_scan_manifest, read=read),
    )
    monkeypatch.setattr(
        chunk_stage,
        "convert_chunk_manifest",
        functools.partial(docproc_text.convert_chunk_manifest, read=read),
    )
    return bodies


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
                select(
                    DocumentChunk.chunk_index,
                    DocumentChunk.text,
                    DocumentChunk.token_count,
                    DocumentChunk.page_number,
                    DocumentChunk.chunk_hash,
                )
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
            "language": (document.language, document.language_confidence),
            "dlp": document.dlp_scan_result,
            "chunks": [tuple(row) for row in chunks],
            "docproc": [(e["stage"], e["outcome"], e.get("reason")) for e in outputs],
        }


def _run(env: IngestionEnv, content: bytes, task_id: str) -> tuple[Seeded, dict[str, Any]]:
    env.set_content(content)
    seeded = env.seed()
    _process(env, seeded, task_id)
    return seeded, env.run_async(_state(env, seeded))


def test_docproc_text_results_index_like_the_python_path(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = ("Le café est très élégant et la maison est grande.\n\n" + PII_TEXT + "\n") * 3
    _, baseline = _run(env, content.encode(), "task-python")
    bodies = _docproc(env, monkeypatch, "rust")

    def no_scan(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("the dlp stage must use the docproc counts")

    monkeypatch.setattr(dlp_stage, "scan_text_for_dlp", no_scan)
    seeded, state = _run(env, content.encode(), "task-rust")
    assert state["status"] == DocumentStatus.indexed
    assert state["docproc"] == [("clean", "rust", None), ("chunk", "rust", None)]
    # Same chunks (text, tokens, citation pages, chunk_hash), language, and DLP result.
    assert state["chunks"] and state["chunks"] == baseline["chunks"]
    assert state["language"] == baseline["language"]
    assert state["dlp"] == baseline["dlp"] and state["dlp"]["total_findings"] > 0
    org = str(seeded.organization_id)
    assert [b["object_key"].rsplit("/", 1)[-1] for b in bodies] == [
        "clean-rust-input.json",
        "chunk-rust-input.json",
    ]
    for body in bodies:
        assert body["organization_id"] == org
        assert body["object_key"].startswith(f"uploads/{org}/")
        assert "/docproc/base/" in body["object_key"]
    # Only the staged inputs were written; the upload object was never replaced.
    assert sorted(env.fakes.storage.written) == sorted(b["object_key"] for b in bodies)


def test_docproc_dlp_counts_quarantine_like_the_python_scan(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "dlp_action", "quarantine")
    monkeypatch.setattr(settings, "dlp_min_findings", 2)
    _docproc(env, monkeypatch, "rust")
    env.set_content(PII_TEXT.encode())
    seeded = env.seed()
    with pytest.raises(PermanentTaskError):
        _process(env, seeded, "task-quarantine")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == DocumentStatus.quarantined
    assert state["dlp"]["action"] == "quarantine"
    assert {f["category"] for f in state["dlp"]["findings"]} >= {"ssn", "email_address"}
    assert ("clean", "rust", None) in state["docproc"]


def test_shadow_mode_matches_and_keeps_python_results(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = ("# Handbook\n\n" + PII_TEXT).encode()
    _, baseline = _run(env, content, "task-python")
    _docproc(env, monkeypatch, "shadow")
    _, state = _run(env, content, "task-shadow")
    assert state["chunks"] == baseline["chunks"]
    assert state["docproc"] == [("clean", "match", None), ("chunk", "match", None)]


@pytest.mark.isolation
def test_another_organizations_object_is_never_staged_or_sent(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies = _docproc(env, monkeypatch, "rust")
    other = env.seed()
    env.set_content(PII_TEXT.encode())
    seeded = env.seed()

    async def point_at_other_org() -> None:
        async with env.factory() as session:
            document = await session.get(Document, seeded.document_id)
            assert document is not None
            document.storage_object_key = f"uploads/{other.organization_id}/x/doc.txt"
            await session.commit()

    env.run_async(point_at_other_org())
    _process(env, seeded, "task-isolation")
    state = env.run_async(_state(env, seeded))
    assert bodies == [] and env.fakes.storage.written == {}
    assert state["docproc"] == [
        ("clean", "fallback", "unsupported"),
        ("chunk", "fallback", "unsupported"),
    ]


def test_a_text_that_cannot_be_staged_stays_on_python(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    bodies = _docproc(env, monkeypatch, "rust")

    def refuse(*_args: Any, **_kwargs: Any) -> bytes:
        raise DocprocError("unsupported")

    monkeypatch.setattr(docproc_text, "encode_input", refuse)
    _, state = _run(env, PII_TEXT.encode(), "task-unencodable")
    assert state["status"] == DocumentStatus.indexed and bodies == []
    assert state["docproc"] == [
        ("clean", "fallback", "unsupported"),
        ("chunk", "fallback", "unsupported"),
    ]
