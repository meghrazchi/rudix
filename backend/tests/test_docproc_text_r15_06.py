"""docproc text stages (R15-06): staged inputs, ``/v1/normalize-scan`` and ``/v1/chunk``
manifests, the clean, dlp, and chunk stages on the docproc engine, and the generated DLP
patterns and parity fixture that keep the Rust port equal to the Python implementation.

The service is emulated here with the Python implementation (the Rust crate's own
``python_parity`` test proves both produce the same output on the same fixture); these tests
prove the worker stages its input, checks and converts the results, and uses them the way
the Python path would.
"""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import httpx
import pytest
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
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
from app.domains.documents.chunking.strategies._base import resolve_encoding
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.dlp_service import (
    DlpFinding,
    dlp_result_from_findings,
    scan_text_for_dlp,
)
from app.domains.documents.services.language_detection_service import (
    detect_language_from_text,
)
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_extracted_sections
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentStatus
from app.models.pipeline import PipelineEvent, PipelineRun
from app.workers import document_tasks
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.ingestion import docproc_text, engines, storage
from app.workers.ingestion.docproc_text import (
    ChunkJobSpec,
    CleanOutcome,
    chunk_job_spec,
    chunk_manifest_fingerprint,
    convert_chunk_manifest,
    convert_scan_manifest,
    encode_input,
    parse_chunk_result,
    parse_scan_result,
    scan_manifest_fingerprint,
    stage_input,
)
from app.workers.ingestion.engines import EngineStage, Fingerprint, RustCall, run_with_engine
from app.workers.ingestion.stages import chunk as chunk_stage
from app.workers.ingestion.stages import clean_detect as clean_stage
from app.workers.ingestion.stages import dlp as dlp_stage
from app.workers.ingestion.stages.chunk import chunk_fingerprint
from app.workers.ingestion.stages.clean_detect import clean_fingerprint
from scripts.docproc_corpus import dlp_patterns, text_parity

SECRET = "s" * 32
ORG = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
DOC = UUID("5a1d9c3e-7b2f-4e6a-8c0d-1f3b5d7e9a2c")
SCAN_KEY = f"uploads/{ORG}/u/{DOC}/docproc/base/clean-rust.json"
CHUNK_KEY = f"uploads/{ORG}/u/{DOC}/docproc/base/chunk-rust.json"
PII_TEXT = (
    "Payroll memo for the finance team.\n\nEmployee SSN 123-45-6789 and 123-45-6780, "
    "contact jane.doe@corp.io or 555-123-4567 for card 4111 1111 1111 1111."
)
PAGES = [(1, "Intro\x00  page\t\tone has enough text."), (2, PII_TEXT), (3, "  ")]


# --- emulated docproc results (the Rust layout, built with the Python implementation) ----


def _manifest(kind: str, key: str, raw: bytes, **extra: Any) -> dict[str, Any]:
    return {
        "version": 1,
        "kind": kind,
        "engine": "docproc",
        "result_key": key,
        "result_sha256": hashlib.sha256(raw).hexdigest(),
        "result_bytes": len(raw),
        "reused": False,
        **extra,
    }


def scan_result(pages: list[tuple[int, str]], key: str = SCAN_KEY) -> tuple[bytes, dict]:
    sections = [ExtractedSection(n, t, len(t)) for n, t in pages]
    cleaned, stats = clean_extracted_sections(sections)
    joined = "\n".join(s.text for s in cleaned if s.text)
    language = detect_language_from_text(joined)
    dlp = scan_text_for_dlp(joined, enabled=True, action="warn", min_findings=1)
    document = {
        "version": 1,
        "engine": "docproc",
        "duration_ms": 1,
        "pages": [
            {"page_number": s.page_number, "text": s.text, "char_count": len(s.text)}
            for s in cleaned
        ],
        "stats": asdict(stats),
        "language": {"code": language.language_code, "confidence": language.confidence},
        "dlp": {
            "findings": [asdict(f) for f in dlp.findings],
            "total_findings": dlp.total_findings,
            "skipped": dlp.skipped,
        },
        "source_sha256": "0" * 64,
        "options_digest": "1" * 64,
    }
    raw = json.dumps(document).encode()
    fingerprint = clean_fingerprint(CleanOutcome(cleaned, stats)).to_record()
    manifest = _manifest(
        "normalize-scan", key, raw, page_count=len(cleaned), fingerprint=fingerprint
    )
    return raw, manifest


def _service(spec: ChunkJobSpec) -> ChunkingService:
    return ChunkingService(
        strategy=spec.strategy,
        chunk_size_tokens=spec.chunk_size_tokens,
        chunk_overlap_tokens=spec.chunk_overlap_tokens,
        embedding_model=spec.embedding_model,
        index_version=spec.index_version,
    )


def python_chunks(pages: list[tuple[int, str]], spec: ChunkJobSpec) -> list[Any]:
    """The Python strategy's chunks; on a thread, as callers may run inside an event loop."""
    sections = [ExtractedSection(n, t, len(t)) for n, t in pages]
    coroutine = _service(spec).chunk(document_id=DOC, pages=sections)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coroutine).result()


def chunk_result(
    pages: list[tuple[int, str]], spec: ChunkJobSpec, key: str = CHUNK_KEY
) -> tuple[bytes, dict]:
    chunks = python_chunks(pages, spec)
    document = {
        "version": 1,
        "engine": "docproc",
        "duration_ms": 1,
        "strategy": spec.strategy,
        "strategy_version": "1.0",
        "encoding": spec.encoding,
        "chunks": [
            {
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "text": c.text,
                "token_count": c.token_count,
                "section_path": c.section_path,
                "block_type": c.block_type,
            }
            for c in chunks
        ],
        "source_sha256": "0" * 64,
        "options_digest": "1" * 64,
    }
    raw = json.dumps(document).encode()
    manifest = _manifest(
        "chunk",
        key,
        raw,
        strategy=spec.strategy,
        chunk_count=len(chunks),
        fingerprint=chunk_fingerprint(chunks).to_record(),
    )
    return raw, manifest


def _spec(strategy: str = "heading_aware") -> ChunkJobSpec:
    spec = chunk_job_spec(
        ChunkingService(
            strategy=strategy,
            chunk_size_tokens=40,
            chunk_overlap_tokens=8,
            embedding_model="text-embedding-3-small",
            index_version="v1",
        )
    )
    assert spec is not None
    return spec


def _rehash(raw_document: dict[str, Any], manifest: dict[str, Any]) -> bytes:
    raw = json.dumps(raw_document).encode()
    manifest["result_bytes"] = len(raw)
    manifest["result_sha256"] = hashlib.sha256(raw).hexdigest()
    return raw


# --- generated patterns and parity fixture -------------------------------------------------


def test_the_rust_dlp_patterns_are_generated_from_the_python_definitions() -> None:
    assert dlp_patterns.is_current(), "run: backend/scripts/docproc_text_parity.py patterns"
    generated = dlp_patterns.generate()
    assert [p["category"] for p in generated["patterns"]] == [
        "ssn",
        "credit_card",
        "email_address",
        "phone_number",
        "iban",
    ]
    ssn = generated["patterns"][0]
    assert ssn["ascii"] is True and "(?!" not in ssn["regex"]
    assert [g["group"] for g in ssn["guards"]] == [1, 2, 3]


def test_the_rust_parity_fixture_is_what_python_produces_now() -> None:
    assert text_parity.FIXTURE_PATH.read_text(encoding="utf-8") == text_parity.render(), (
        "run: backend/scripts/docproc_text_parity.py fixtures"
    )


@pytest.mark.parametrize(
    ("pattern", "flags", "message"),
    [
        (r"a(?=b)", re.UNICODE, "look-around"),
        (r"(?<=a)b", re.UNICODE, "look-around"),
        (r"a+(?!b)c", re.UNICODE, "variable-width"),
        (r"(a|b)(?!b)c", re.UNICODE, "variable-width"),
        (r"(a)\1", re.UNICODE, "backreference"),
        (r"[\S]", re.UNICODE, "inside a character class"),
        (r"[a[b]", re.UNICODE, "nested"),
        (r"[ab", re.UNICODE, "unterminated"),
        (r"(a", re.UNICODE, "unbalanced"),
        (r"a{x}(?!b)c", re.UNICODE, "malformed quantifier"),
        (r"(?!a(?:b))c", re.UNICODE, "inside a lookahead"),
        (r"(?!a)|b", re.UNICODE, "without an atom"),
        (r"(?!a)", re.UNICODE, "without an atom"),
        ("(?!a)\\", re.UNICODE, "dangling"),
        (r"abc", re.UNICODE | re.IGNORECASE, "flags"),
    ],
)
def test_the_pattern_converter_refuses_what_it_cannot_translate(
    pattern: str, flags: int, message: str
) -> None:
    compiled: Any = SimpleNamespace(pattern=pattern, flags=flags)
    with pytest.raises(dlp_patterns.UnsupportedPattern, match=message):
        dlp_patterns.convert_pattern("x", compiled)


def test_the_pattern_converter_translates_space_groups_and_lookaheads() -> None:
    unicode = dlp_patterns.convert_pattern("x", re.compile(r"\b(a)\s[\s,]\S(?!0{2})\d{2}(c|d)"))
    assert unicode == {
        "category": "x",
        "ascii": False,
        "regex": r"\b(?:a)[\s\x1c-\x1f][\s\x1c-\x1f,][^\s\x1c-\x1f](\d{2})(?:c|d)",
        "guards": [{"group": 1, "regex": "^(?:0{2})"}],
    }
    ascii_mode = dlp_patterns.convert_pattern("y", re.compile(r"^(?:ab)x{2}(?!1)\d", re.ASCII))
    assert ascii_mode["regex"] == r"(?-u)^(?:ab)x{2}(\d)"
    assert ascii_mode["guards"] == [{"group": 1, "regex": "(?-u)^(?:1)"}]


# --- DLP policy on precomputed counts ------------------------------------------------------


def test_dlp_policy_applies_to_precomputed_counts() -> None:
    findings = [DlpFinding("ssn", 2), DlpFinding("iban", 1)]
    blocked = dlp_result_from_findings(findings, action="reject", min_findings=3)
    assert (blocked.action, blocked.total_findings) == ("reject", 3)
    below = dlp_result_from_findings(findings, action="reject", min_findings=4)
    assert below.action == "allow" and below.findings == findings
    skipped = dlp_result_from_findings([], action="reject", min_findings=0, skipped=True)
    assert skipped.skipped and skipped.action == "allow"
    # The Python scan decides exactly as its counts do.
    text = "SSN 123-45-6789, 123-45-6780 and 123-45-6781"
    scanned = scan_text_for_dlp(text, action="quarantine", min_findings=3)
    again = dlp_result_from_findings(scanned.findings, action="quarantine", min_findings=3)
    assert again.to_dict() == scanned.to_dict() and again.action == "quarantine"


# --- staged input --------------------------------------------------------------------------


def test_encode_input_writes_utf8_json_and_refuses_lone_surrogates() -> None:
    raw = encode_input([(2, "é text"), (1, "")])
    assert json.loads(raw) == {
        "version": 1,
        "pages": [{"page_number": 2, "text": "é text"}, {"page_number": 1, "text": ""}],
    }
    assert "é".encode() in raw
    with pytest.raises(DocprocError) as error:
        encode_input([(1, "bad \ud800 surrogate")])
    assert error.value.reason == "unsupported"
    assert "surrogate" not in str(error.value)


async def test_stage_input_writes_the_pages_and_maps_failures() -> None:
    written: list[dict[str, Any]] = []

    def write(**kwargs: Any) -> None:
        written.append(kwargs)

    await stage_input([(1, "x")], bucket="b", object_key="k-input.json", write=write)
    assert written[0]["object_key"] == "k-input.json" and written[0]["bucket"] == "b"
    assert written[0]["content_type"] == "application/json"
    assert json.loads(written[0]["data"])["pages"] == [{"page_number": 1, "text": "x"}]

    def broken(**_kwargs: Any) -> None:
        raise TransientTaskError("Object storage write failed")

    with pytest.raises(DocprocError) as error:
        await stage_input([(1, "x")], bucket="b", object_key="k", write=broken)
    assert error.value.reason == "stage_input_failed"

    def slow(**_kwargs: Any) -> None:
        raise SoftTimeLimitExceeded()

    with pytest.raises(SoftTimeLimitExceeded):
        await stage_input([(1, "x")], bucket="b", object_key="k", write=slow)


def test_write_object_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    class Minio:
        def put_object(self, **kwargs: Any) -> None:
            calls.append(kwargs)

    monkeypatch.setattr(storage.minio_module, "get_minio_client", lambda: Minio())
    storage._write_object_bytes(bucket="b", object_key="k", data=b"{}", content_type="x")
    assert calls == [{"Bucket": "b", "Key": "k", "Body": b"{}", "ContentType": "x"}]

    class Broken:
        def put_object(self, **_kwargs: Any) -> None:
            raise RuntimeError("endpoint secret-host refused")

    monkeypatch.setattr(storage.minio_module, "get_minio_client", lambda: Broken())
    with pytest.raises(TransientTaskError, match=r"^Object storage write failed$"):
        storage._write_object_bytes(bucket="b", object_key="k", data=b"", content_type="x")
    monkeypatch.setattr(storage.minio_module, "get_minio_client", lambda: None)
    with pytest.raises(TransientTaskError, match="unavailable"):
        storage._write_object_bytes(bucket="b", object_key="k", data=b"", content_type="x")


# --- normalize-scan results ----------------------------------------------------------------


def test_scan_result_converts_to_the_python_clean_outcome() -> None:
    raw, manifest = scan_result(PAGES)
    outcome = parse_scan_result(raw, manifest, result_key=SCAN_KEY, page_numbers=[1, 2, 3])
    cleaned, stats = clean_extracted_sections([ExtractedSection(n, t, len(t)) for n, t in PAGES])
    assert outcome.sections == cleaned and outcome.stats == stats
    joined = "\n".join(s.text for s in cleaned if s.text)
    assert outcome.language == detect_language_from_text(joined)
    assert outcome.dlp_findings == scan_text_for_dlp(joined).findings
    assert outcome.dlp_findings and outcome.dlp_skipped is False
    # The manifest fingerprint is what the Python result fingerprints to.
    assert scan_manifest_fingerprint(manifest) == clean_fingerprint(outcome)
    assert clean_fingerprint(outcome) == clean_fingerprint(CleanOutcome(cleaned, stats))


@pytest.mark.parametrize(
    "change",
    [
        lambda d, m: m.update(kind="chunk"),
        lambda d, m: m.update(result_key="other.json"),
        lambda d, m: d.update(version=2),
        lambda d, m: d["pages"].pop(),
        lambda d, m: d["pages"][0].update(char_count=1),
        lambda d, m: d["pages"][0].update(page_number="1"),
        lambda d, m: d["stats"].pop("pages_total"),
        lambda d, m: d["stats"].update(pages_total=True),
        lambda d, m: d.update(language={"code": "xx", "confidence": 0.5}),
        lambda d, m: d.update(language={"code": "en", "confidence": "high"}),
        lambda d, m: d.update(language=None),
        lambda d, m: d["dlp"].update(findings=[{"category": "ssn", "count": 0}]),
        lambda d, m: d["dlp"].update(total_findings=99),
        lambda d, m: d["dlp"].update(skipped="no"),
        lambda d, m: d["dlp"].update(findings={}),
        lambda d, m: d.update(pages=[1]),
    ],
)
def test_unexpected_scan_results_are_refused(change: Any) -> None:
    raw, manifest = scan_result(PAGES)
    document = json.loads(raw)
    change(document, manifest)
    raw = _rehash(document, manifest)
    with pytest.raises(ValueError, match="unexpected docproc text manifest"):
        parse_scan_result(raw, manifest, result_key=SCAN_KEY, page_numbers=[1, 2, 3])


def test_scan_results_must_be_the_bytes_the_manifest_describes() -> None:
    raw, manifest = scan_result(PAGES)
    with pytest.raises(ValueError):
        parse_scan_result(raw + b" ", manifest, result_key=SCAN_KEY, page_numbers=[1, 2, 3])
    tampered = raw.replace(b"Payroll", b"Paydays")
    assert len(tampered) == len(raw)
    with pytest.raises(ValueError):
        parse_scan_result(tampered, manifest, result_key=SCAN_KEY, page_numbers=[1, 2, 3])


@pytest.mark.parametrize(
    "manifest",
    [
        {"kind": "normalize-scan", "version": 1},
        {"kind": "normalize-scan", "version": 1, "fingerprint": {"counts": {}, "hashes": {}}},
        {"kind": "extract", "version": 1, "fingerprint": {}},
    ],
)
def test_unexpected_scan_fingerprints_are_refused(manifest: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        scan_manifest_fingerprint(manifest)


async def test_convert_scan_manifest_reads_only_the_requested_key() -> None:
    raw, manifest = scan_result(PAGES)
    reads: list[str] = []

    def read(*, bucket: str, object_key: str) -> bytes:
        reads.append(object_key)
        return raw

    outcome = await convert_scan_manifest(
        manifest, bucket="b", result_key=SCAN_KEY, page_numbers=[1, 2, 3], read=read
    )
    assert reads == [SCAN_KEY] and len(outcome.sections) == 3
    with pytest.raises(ValueError):
        await convert_scan_manifest(
            manifest, bucket="b", result_key="other.json", page_numbers=[1], read=read
        )
    assert reads == [SCAN_KEY]


# --- chunk results -------------------------------------------------------------------------


def test_chunk_job_spec_covers_the_ported_strategies_only() -> None:
    assert _spec("token_recursive").options() == {
        "strategy": "token_recursive",
        "chunk_size_tokens": 40,
        "chunk_overlap_tokens": 8,
        "min_tokens": 5,
        "encoding": resolve_encoding("text-embedding-3-small").name,
    }
    for strategy in ("hierarchical", "adaptive_hybrid"):
        assert chunk_job_spec(ChunkingService(strategy=strategy)) is None
    assert chunk_job_spec(SimpleNamespace()) is None
    service: Any = ChunkingService(strategy="page_aware")
    service.embedding_model = None
    assert chunk_job_spec(service) is None


def test_chunk_result_converts_to_the_python_payloads() -> None:
    spec = _spec()
    pages = [(1, "# Policy\n\nShort intro text for the policy."), (2, PII_TEXT * 3)]
    raw, manifest = chunk_result(pages, spec)
    chunks = parse_chunk_result(raw, manifest, result_key=CHUNK_KEY, spec=spec, document_id=DOC)
    assert len(chunks) > 1
    assert chunks == python_chunks(pages, spec)
    assert chunk_manifest_fingerprint(manifest) == chunk_fingerprint(chunks)


@pytest.mark.parametrize(
    "change",
    [
        lambda d, m: d.update(strategy="token_fixed"),
        lambda d, m: d.update(strategy_version="2.0"),
        lambda d, m: d.update(encoding="o200k_base"),
        lambda d, m: d["chunks"][0].update(chunk_index=5),
        lambda d, m: d["chunks"][0].update(text=""),
        lambda d, m: d["chunks"][0].update(token_count=0),
        lambda d, m: d["chunks"][0].update(page_number="1"),
        lambda d, m: d["chunks"][0].update(section_path=3),
        lambda d, m: m.update(chunk_count=99),
        lambda d, m: d.update(chunks={}),
    ],
)
def test_unexpected_chunk_results_are_refused(change: Any) -> None:
    raw, manifest = chunk_result([(1, PII_TEXT)], _spec())
    document = json.loads(raw)
    change(document, manifest)
    raw = _rehash(document, manifest)
    with pytest.raises(ValueError, match="unexpected docproc text manifest"):
        parse_chunk_result(raw, manifest, result_key=CHUNK_KEY, spec=_spec(), document_id=DOC)


async def test_convert_chunk_manifest_reads_only_the_requested_key() -> None:
    spec = _spec()
    raw, manifest = chunk_result([(1, PII_TEXT)], spec)
    reads: list[str] = []

    def read(*, bucket: str, object_key: str) -> bytes:
        reads.append(object_key)
        return raw

    chunks = await convert_chunk_manifest(
        manifest, bucket="b", result_key=CHUNK_KEY, spec=spec, document_id=DOC, read=read
    )
    assert chunks and chunks[0].strategy_name == "heading_aware" and reads == [CHUNK_KEY]
    with pytest.raises(ValueError):
        await convert_chunk_manifest(
            manifest, bucket="b", result_key="x.json", spec=spec, document_id=DOC, read=read
        )
    assert reads == [CHUNK_KEY]
    with pytest.raises(ValueError):
        chunk_manifest_fingerprint({"kind": "chunk", "version": 1, "fingerprint": []})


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
    service = _service(_spec())
    assert chunk_stage._rust_call(_ctx(), foreign, service, sections) is None


async def test_chunk_job_stages_the_cleaned_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_chunk_engine", "rust")
    staged: list[Any] = []

    async def fake_stage(pages: Any, **kwargs: Any) -> None:
        staged.append((pages, kwargs))

    monkeypatch.setattr(chunk_stage, "stage_input", fake_stage)
    service: Any = _service(_spec())
    service.last_adaptive_selection = object()
    sections = [ExtractedSection(1, PII_TEXT, len(PII_TEXT))]
    call = chunk_stage._rust_call(_ctx(), _document(), service, sections)
    assert call is not None and call.prepare is not None and call.convert is not None
    assert call.job.options == {**_spec().options(), "result_key": CHUNK_KEY}
    await call.prepare()
    assert staged == [([(1, PII_TEXT)], {"bucket": "b", "object_key": call.job.object_key})]
    raw, manifest = chunk_result([(1, PII_TEXT)], _spec())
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


# --- whole ingestion runs on the emulated service -------------------------------------------


@pytest.fixture
def env(ingestion_env: IngestionEnv) -> IngestionEnv:  # noqa: F811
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
        staged = json.loads(env.fakes.minio.written[body["object_key"]])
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
    assert sorted(env.fakes.minio.written) == sorted(b["object_key"] for b in bodies)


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
    assert bodies == [] and env.fakes.minio.written == {}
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
