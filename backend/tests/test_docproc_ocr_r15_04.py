"""docproc OCR manifests (R15-04): fingerprint, result conversion, and the contract with the
Rust service (`services/docproc/crates/core/tests/fixtures/ocr_*_v1.json`)."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.domains.documents.services.ocr_service import OcrDocumentResult, OcrPageResult
from app.workers.ingestion import docproc_ocr
from app.workers.ingestion.docproc_ocr import (
    convert_ocr_manifest,
    ocr_manifest_fingerprint,
    parse_ocr_result,
)
from app.workers.ingestion.engines import EngineStage
from app.workers.ingestion.stages import ocr as ocr_stage

_FIXTURES = Path(__file__).resolve().parents[2] / "services/docproc/crates/core/tests/fixtures"
_KEY = "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/doc/docproc/base/ocr-rust.json"


def _raw() -> bytes:
    return (_FIXTURES / "ocr_result_v1.json").read_bytes()


def _manifest() -> dict[str, Any]:
    return json.loads((_FIXTURES / "ocr_manifest_v1.json").read_text())


def _with_result(document: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    raw = json.dumps(document).encode()
    manifest = _manifest()
    manifest["result_bytes"] = len(raw)
    manifest["result_sha256"] = hashlib.sha256(raw).hexdigest()
    return raw, manifest


def test_rust_fixture_converts_to_the_python_result() -> None:
    result = parse_ocr_result(_raw(), _manifest())
    assert isinstance(result, OcrDocumentResult)
    assert result.status == "partial"
    assert result.languages == ["deu", "eng"]
    assert result.duration_ms == 455
    assert result.avg_confidence == 0.206
    assert result.avg_tesseract_confidence == 0.91
    assert [p.page_number for p in result.pages] == [2, 5, 1]
    first, failed, empty = result.pages
    assert first == OcrPageResult(
        page_number=2,
        text="Grüße aus dem Lager.\nZweite Zeile",
        languages=["deu", "eng"],
        status="completed",
        warning=None,
        confidence=0.413,
        tesseract_confidence=0.91,
    )
    assert failed.status == "failed"
    assert failed.warning == "OCR failed on page 5: page_out_of_range"
    assert empty.text == "" and empty.tesseract_confidence is None


def test_pdf_open_failures_keep_the_python_wording() -> None:
    document = json.loads(_raw())
    for page in document["pages"]:
        page.update(status="failed", text="", warning="pdf_open_failed", confidence=0.0)
    document["status"] = "failed"
    raw, manifest = _with_result(document)
    for page in manifest["pages"]:
        page["status"] = "failed"
    result = parse_ocr_result(raw, manifest)
    assert {p.warning for p in result.pages} == {"PDF open failed: pdf_open_failed"}


def test_rust_fingerprint_matches_the_python_fingerprint() -> None:
    """The service hashes exactly like ``ocr_fingerprint`` (cross-language contract)."""
    rust = ocr_manifest_fingerprint(_manifest())
    python = ocr_stage.ocr_fingerprint(parse_ocr_result(_raw(), _manifest()))
    assert rust == python
    assert rust.differing(python) == []


def test_density_confidence_matches_the_python_heuristic() -> None:
    from app.domains.documents.services.ocr_service import _char_density_confidence

    result = parse_ocr_result(_raw(), _manifest())
    for page in result.pages:
        if page.status == "completed":
            assert page.confidence == round(_char_density_confidence(page.text), 3)


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(kind="extract"),
        lambda m: m.update(version=2),
        lambda m: m.update(pages="none"),
        lambda m: m.update(pages=["x"]),
        lambda m: m.update(fingerprint=None),
        lambda m: m["fingerprint"].update(counts=[]),
        lambda m: m["fingerprint"]["counts"].update(pages=True),
        lambda m: m["fingerprint"]["counts"].pop("pages_failed"),
        lambda m: m["fingerprint"]["hashes"].update(text=7),
    ],
)
def test_malformed_manifests_are_refused(change: Any) -> None:
    manifest = _manifest()
    change(manifest)
    with pytest.raises(ValueError, match="unexpected docproc OCR manifest"):
        ocr_manifest_fingerprint(manifest)


def test_result_must_be_the_object_the_manifest_describes() -> None:
    manifest = _manifest()
    with pytest.raises(ValueError):
        parse_ocr_result(_raw() + b" ", manifest)
    tampered = _raw().replace(b"Lager", b"Lageq")
    with pytest.raises(ValueError):
        parse_ocr_result(tampered, manifest)
    other_pages = copy.deepcopy(manifest)
    other_pages["pages"][0]["page_number"] = 3
    with pytest.raises(ValueError):
        parse_ocr_result(_raw(), other_pages)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=2),
        lambda d: d.update(languages="deu"),
        lambda d: d.update(languages=[1]),
        lambda d: d.update(status="done"),
        lambda d: d.update(duration_ms="1"),
        lambda d: d.update(pages={}),
        lambda d: d["pages"].__setitem__(0, "page"),
        lambda d: d["pages"][0].update(page_number="2"),
        lambda d: d["pages"][0].update(status="skipped"),
        lambda d: d["pages"][0].update(text=None),
        lambda d: d["pages"][0].update(warning=3),
        lambda d: d["pages"][0].update(confidence="high"),
        lambda d: d["pages"][0].update(tesseract_confidence="0.9"),
        lambda d: d.update(avg_confidence="0.2"),
        lambda d: d.update(avg_tesseract_confidence=[]),
    ],
)
def test_malformed_results_are_refused(change: Any) -> None:
    document = json.loads(_raw())
    change(document)
    raw, manifest = _with_result(document)
    with pytest.raises(ValueError):
        parse_ocr_result(raw, manifest)


def test_results_without_averages_convert() -> None:
    document = json.loads(_raw())
    document["avg_confidence"] = None
    document["avg_tesseract_confidence"] = None
    raw, manifest = _with_result(document)
    result = parse_ocr_result(raw, manifest)
    assert result.avg_confidence is None and result.avg_tesseract_confidence is None


def test_convert_reads_only_the_requested_result_key() -> None:
    reads: list[dict[str, str]] = []

    def read(**kwargs: str) -> bytes:
        reads.append(kwargs)
        return _raw()

    result = asyncio.run(
        convert_ocr_manifest(_manifest(), bucket="documents", result_key=_KEY, read=read)
    )
    assert result.status == "partial"
    assert reads == [{"bucket": "documents", "object_key": _KEY}]
    with pytest.raises(ValueError):
        asyncio.run(
            convert_ocr_manifest(
                _manifest(), bucket="documents", result_key=_KEY + ".other", read=read
            )
        )
    assert len(reads) == 1
    bad = _manifest()
    bad["kind"] = "chunk"
    with pytest.raises(ValueError):
        asyncio.run(convert_ocr_manifest(bad, bucket="documents", result_key=_KEY, read=read))


def test_the_default_reader_is_the_storage_helper() -> None:
    assert convert_ocr_manifest.__kwdefaults__["read"] is docproc_ocr._read_object_bytes


def test_rust_call_wires_conversion_and_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    organization_id = "0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f"
    ctx = SimpleNamespace(organization_id=organization_id, document_id="doc-1")
    document = SimpleNamespace(
        storage_object_key=f"uploads/{organization_id}/u/doc.pdf",
        storage_bucket="documents",
        current_version_id=None,
    )
    detection = SimpleNamespace(ocr_candidate_pages=[2])
    call = ocr_stage._rust_call(ctx, document, detection, "deu")  # type: ignore[arg-type]
    assert call is not None
    assert call.job.operation == EngineStage.ocr.operation
    assert (
        call.job.options["result_key"]
        == f"uploads/{organization_id}/u/doc/docproc/base/ocr-python.json"
    )
    assert call.fingerprint is ocr_manifest_fingerprint
    seen: dict[str, Any] = {}

    async def fake_convert(manifest: dict[str, Any], *, bucket: str, result_key: str) -> str:
        seen.update(manifest=manifest, bucket=bucket, result_key=result_key)
        return "converted"

    monkeypatch.setattr(ocr_stage, "convert_ocr_manifest", fake_convert)
    assert asyncio.run(call.convert({"kind": "ocr"})) == "converted"
    assert seen == {
        "manifest": {"kind": "ocr"},
        "bucket": "documents",
        "result_key": call.job.options["result_key"],
    }


def test_snapshot_entries_carry_tesseract_confidence_only_when_reported() -> None:
    python_page = OcrPageResult(2, "t", ["eng"], "completed", confidence=0.5)
    rust_page = OcrPageResult(
        2, "t", ["eng"], "completed", confidence=0.5, tesseract_confidence=0.9
    )
    assert ocr_stage._page_confidence(python_page) == {
        "page_number": 2,
        "status": "completed",
        "confidence": 0.5,
    }
    assert ocr_stage._page_confidence(rust_page)["tesseract_confidence"] == 0.9
