"""docproc extract manifests (R15-05): fingerprint, route, result conversion, and the
contract with the Rust service (`services/docproc/crates/core/tests/fixtures/extract_*_v1.json`)."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.clients.docproc_client import DocprocError
from app.domains.documents.extraction.models import (
    BoundingBox,
    DocumentProfile,
    TableCell,
    page_to_section,
)
from app.workers.ingestion import docproc_extract
from app.workers.ingestion.docproc_extract import (
    convert_extract_manifest,
    extract_manifest_fingerprint,
    parse_extract_result,
    route_reason,
)
from app.workers.ingestion.stages import extract as extract_stage

_FIXTURES = Path(__file__).resolve().parents[2] / "services/docproc/crates/core/tests/fixtures"
_KEY = "uploads/0b6f3d2a-1c4e-4a8b-9e2f-3d5c7a9b1e0f/u/doc/docproc/base/pdf-rust.json"


def _raw() -> bytes:
    return (_FIXTURES / "extract_result_v1.json").read_bytes()


def _manifest() -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads((_FIXTURES / "extract_manifest_v1.json").read_text())
    return manifest


def _with_result(document: dict[str, Any]) -> tuple[bytes, dict[str, Any]]:
    raw = json.dumps(document).encode()
    manifest = _manifest()
    manifest["result_bytes"] = len(raw)
    manifest["result_sha256"] = hashlib.sha256(raw).hexdigest()
    manifest["pages"] = [{"page_number": p["page_number"]} for p in document["pages"]]
    return raw, manifest


def _parse(raw: bytes, manifest: dict[str, Any]) -> Any:
    return parse_extract_result(raw, manifest, min_chars_per_page=30)


def test_rust_fixture_converts_to_the_python_result() -> None:
    result = _parse(_raw(), _manifest())
    assert result.extraction_engine == "docproc"
    assert result.page_count == 3 and result.duration_ms == 31
    assert result.warnings == ["Page 2 extraction failed: page_read_failed"]
    first, failed, empty = result.pages
    assert first.text_blocks[0].text == "Grüße: shipments by region"
    assert first.text_blocks[0].bbox == BoundingBox(72.0, 56.9, 251.7, 76.2)
    table = first.table_blocks[0]
    assert table.confidence == 0.9 and table.extraction_engine == "docproc"
    assert table.json_data == (("Region", "Orders"), ("North", "48"))
    assert table.cells[3] == TableCell(row=1, col=1, text="48")
    assert (table.row_count, table.col_count) == (2, 2)
    assert first.image_blocks[0].confidence == 0.95
    assert page_to_section(first).text.endswith("[Image on page 1]")
    assert failed.warnings == ["Page 2 extraction failed: page_read_failed"]
    assert failed.requires_ocr and failed.char_count == 0
    assert empty.requires_ocr and empty.warnings == []
    # Classified with the Python rules: every page's text coverage is below the scanned
    # threshold (0.05).
    assert result.document_profile == DocumentProfile.scanned
    assert result.total_table_blocks == 1 and result.total_image_blocks == 1
    assert result.extraction_confidence == pytest.approx(1 / 3)
    assert result.page_summaries is not None and len(result.page_summaries) == 3
    snapshot = result.to_snapshot()
    assert snapshot["extraction_engine"] == "docproc"
    assert "shipments" not in json.dumps(snapshot)


async def test_rust_fingerprint_matches_the_page_sink_fingerprint() -> None:
    """The service hashes exactly like ``_PageSink.fingerprint`` (cross-language contract)."""

    class Writer:
        parts_written = 0

        async def add(self, record: Any, slot: int | None = None) -> None:
            return None

    sink = extract_stage._PageSink.__new__(extract_stage._PageSink)
    extract_stage._PageSink.__init__(sink, SimpleNamespace(), defer_ocr_candidates=False)  # type: ignore[arg-type]
    sink.writer = Writer()  # type: ignore[assignment]
    for page in _parse(_raw(), _manifest()).pages:
        await sink.add(page_to_section(page), extract_stage._page_extras(page))
    rust = extract_manifest_fingerprint(_manifest())
    assert rust == sink.fingerprint()
    assert rust.differing(sink.fingerprint()) == []


@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(kind="ocr"),
        lambda m: m.update(version=2),
        lambda m: m.update(pages="none"),
        lambda m: m.update(pages=["x"]),
        lambda m: m.update(route="page_limit"),
        lambda m: m.update(route=[1]),
        lambda m: m.update(fingerprint=None),
        lambda m: m["fingerprint"].update(counts=[]),
        lambda m: m["fingerprint"]["counts"].update(pages=True),
        lambda m: m["fingerprint"]["counts"].pop("tables"),
        lambda m: m["fingerprint"]["hashes"].update(text=7),
    ],
)
def test_malformed_manifests_are_refused(change: Any) -> None:
    manifest = _manifest()
    change(manifest)
    with pytest.raises(ValueError, match="unexpected docproc extract manifest"):
        extract_manifest_fingerprint(manifest)


def test_route_reasons_are_bounded() -> None:
    manifest = _manifest()
    assert route_reason(manifest) is None
    manifest["route"] = ["page_limit", "rotated_page"]
    assert route_reason(manifest) == "page_limit"
    manifest["route"] = ["new_reason_of_a_later_build"]
    assert route_reason(manifest) == "routed"


def test_a_routed_manifest_has_no_fingerprint_to_compare() -> None:
    """Shadow mode records the route reason, as rust mode does, instead of a mismatch."""
    manifest = _manifest()
    manifest["route"] = ["rotated_page"]
    with pytest.raises(DocprocError) as caught:
        extract_manifest_fingerprint(manifest)
    assert caught.value.reason == "rotated_page"


def test_result_must_be_the_object_the_manifest_describes() -> None:
    manifest = _manifest()
    with pytest.raises(ValueError):
        _parse(_raw() + b" ", manifest)
    with pytest.raises(ValueError):
        _parse(_raw().replace(b"North", b"Nerth"), manifest)
    other_pages = copy.deepcopy(manifest)
    other_pages["pages"][0]["page_number"] = 4
    with pytest.raises(ValueError):
        _parse(_raw(), other_pages)


def _page_change(index: int, **values: Any) -> Any:
    return lambda d: d["pages"][index].update(**values)


def _table_change(**values: Any) -> Any:
    return lambda d: d["pages"][0]["tables"][0].update(**values)


@pytest.mark.parametrize(
    "change",
    [
        lambda d: d.update(version=2),
        lambda d: d.update(route=["rotated_page"]),
        lambda d: d.update(page_count="3"),
        lambda d: d.update(duration_ms=None),
        lambda d: d.update(warnings="none"),
        lambda d: d.update(warnings=[1]),
        lambda d: d.update(pages={}),
        lambda d: d["pages"].append("page"),
        _page_change(1, warning="cancelled"),
        _page_change(0, page_number="1"),
        _page_change(0, requires_ocr=1),
        _page_change(0, char_count=1.5),
        _page_change(0, width=None),
        _page_change(0, text_blocks=None),
        _page_change(0, text_blocks=[{"text": 3, "bbox": None}]),
        _page_change(0, text_blocks=[{"text": "x", "bbox": [1, 2, 3]}]),
        _page_change(0, text_blocks=[{"text": "x", "bbox": [1, 2, 3, "4"]}]),
        _page_change(0, images=[["bbox"]]),
        _table_change(detector="lattice"),
        _table_change(table_index=None),
        _table_change(markdown=None),
        _table_change(detector_confidence="high"),
        _table_change(rows="cells"),
        _table_change(rows=[["a", None]]),
        _table_change(rows=[]),
        _table_change(row_count=3),
        _table_change(col_count=5),
    ],
)
def test_malformed_results_are_refused(change: Any) -> None:
    document = json.loads(_raw())
    change(document)
    raw = json.dumps(document).encode()
    manifest = _manifest()
    manifest["result_bytes"] = len(raw)
    manifest["result_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError):
        _parse(raw, manifest)


def test_pages_must_start_at_one_and_follow_each_other() -> None:
    document = json.loads(_raw())
    document["pages"] = document["pages"][1:]
    raw, manifest = _with_result(document)
    with pytest.raises(ValueError):
        _parse(raw, manifest)


def test_whitespace_tables_blank_blocks_and_unplaced_images() -> None:
    document = json.loads(_raw())
    page = document["pages"][0]
    page["tables"][0].update(detector="whitespace", detector_confidence=0.5, bbox=None)
    page["text_blocks"].append({"text": "  \n ", "bbox": None, "reading_order": 1})
    page["images"] = [{"bbox": None}]
    raw, manifest = _with_result(document)
    result = _parse(raw, manifest)
    first = result.pages[0]
    assert first.table_blocks[0].confidence == 0.5 and first.table_blocks[0].bbox is None
    assert len(first.text_blocks) == 1
    assert first.image_blocks[0].confidence == 0.5 and first.image_blocks[0].bbox is None


def test_an_empty_result_converts() -> None:
    document = json.loads(_raw())
    document["pages"] = []
    raw, manifest = _with_result(document)
    result = _parse(raw, manifest)
    assert result.pages == [] and result.extraction_confidence == 0.0
    assert result.document_profile == DocumentProfile.unsupported


def test_convert_reads_only_the_requested_result_key() -> None:
    reads: list[dict[str, str]] = []

    def read(**kwargs: str) -> bytes:
        reads.append(kwargs)
        return _raw()

    def convert(manifest: dict[str, Any], key: str = _KEY) -> Any:
        return asyncio.run(
            convert_extract_manifest(
                manifest, bucket="documents", result_key=key, min_chars_per_page=30, read=read
            )
        )

    assert convert(_manifest()).page_count == 3
    assert reads == [{"bucket": "documents", "object_key": _KEY}]
    with pytest.raises(ValueError):
        convert(_manifest(), _KEY + ".other")
    bad = _manifest()
    bad["kind"] = "chunk"
    with pytest.raises(ValueError):
        convert(bad)
    assert len(reads) == 1


def test_a_routed_document_falls_back_before_the_result_is_read() -> None:
    reads: list[Any] = []

    def read(**kwargs: Any) -> bytes:
        reads.append(kwargs)
        return b""

    manifest = _manifest()
    manifest["route"] = ["table_low_confidence"]
    with pytest.raises(DocprocError) as caught:
        asyncio.run(
            convert_extract_manifest(
                manifest,
                bucket="documents",
                result_key=_KEY,
                min_chars_per_page=30,
                read=read,
            )
        )
    assert caught.value.reason == "table_low_confidence"
    assert reads == []


def test_the_default_reader_is_the_storage_helper() -> None:
    defaults = convert_extract_manifest.__kwdefaults__
    assert defaults is not None
    assert defaults["read"] is docproc_extract._read_object_bytes
