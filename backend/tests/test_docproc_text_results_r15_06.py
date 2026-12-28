"""docproc text (R15-06): staged inputs, and the checks and conversions of
``/v1/normalize-scan`` and ``/v1/chunk`` results and manifests."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from celery.exceptions import SoftTimeLimitExceeded  # type: ignore[import-untyped]
from docproc_text_support import (
    CHUNK_KEY,
    DOC,
    PAGES,
    PII_TEXT,
    SCAN_KEY,
    chunk_result,
    job_spec,
    python_chunks,
    rehash,
    scan_result,
)

from app.clients.docproc_client import DocprocError
from app.domains.documents.chunking.strategies._base import resolve_encoding
from app.domains.documents.services.chunking_service import ChunkingService
from app.domains.documents.services.dlp_service import (
    scan_text_for_dlp,
)
from app.domains.documents.services.language_detection_service import (
    detect_language_from_text,
)
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_extracted_sections
from app.workers.base_task import TransientTaskError
from app.workers.ingestion import storage
from app.workers.ingestion.docproc_text import (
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
from app.workers.ingestion.stages.chunk import chunk_fingerprint
from app.workers.ingestion.stages.clean_detect import clean_fingerprint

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

    class ObjectStorage:
        def put_object(self, **kwargs: Any) -> None:
            calls.append(kwargs)

    monkeypatch.setattr(
        storage.storage_client_module, "get_object_storage_client", lambda: ObjectStorage()
    )
    storage._write_object_bytes(bucket="b", object_key="k", data=b"{}", content_type="x")
    assert calls == [{"Bucket": "b", "Key": "k", "Body": b"{}", "ContentType": "x"}]

    class Broken:
        def put_object(self, **_kwargs: Any) -> None:
            raise RuntimeError("endpoint secret-host refused")

    monkeypatch.setattr(
        storage.storage_client_module, "get_object_storage_client", lambda: Broken()
    )
    with pytest.raises(TransientTaskError, match=r"^Object storage write failed$"):
        storage._write_object_bytes(bucket="b", object_key="k", data=b"", content_type="x")
    monkeypatch.setattr(storage.storage_client_module, "get_object_storage_client", lambda: None)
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
    raw = rehash(document, manifest)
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
    assert job_spec("token_recursive").options() == {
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
    spec = job_spec()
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
    raw, manifest = chunk_result([(1, PII_TEXT)], job_spec())
    document = json.loads(raw)
    change(document, manifest)
    raw = rehash(document, manifest)
    with pytest.raises(ValueError, match="unexpected docproc text manifest"):
        parse_chunk_result(raw, manifest, result_key=CHUNK_KEY, spec=job_spec(), document_id=DOC)


async def test_convert_chunk_manifest_reads_only_the_requested_key() -> None:
    spec = job_spec()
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
