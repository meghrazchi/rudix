"""docproc ``/v1/extract`` manifests (R15-05): the shadow fingerprint and the ``rust`` result.

The service returns a manifest without text (per-page statistics, the route, the
fingerprint, and where the full result is) and writes the result, block and table text
included, to the ``result_key`` the worker asked for
(``<prefix>/docproc/<version>/pdf-<engine>.json``, removed with the document's other
objects). ``rust`` mode first checks the route: a document the service is not sure about
(a table below the confidence threshold, a rotated or too complex page, the page limit)
falls back to the Python path with that reason before anything is read. Otherwise it reads
the object, checks its size and SHA-256 against the manifest, and rebuilds the
``PageExtractionResult`` pages and the ``ExtractionResult`` the Python path produces (the
document profile is classified here, with the Python rules). Anything unexpected raises
``ValueError``, which the engine switch records as ``bad_manifest``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any, cast

from app.clients.docproc_client import DocprocError
from app.domains.documents.extraction.models import (
    BoundingBox,
    ExtractionResult,
    ImageBlock,
    PageExtractionResult,
    TableBlock,
    TableCell,
    TextBlock,
)
from app.domains.documents.extraction.pdf_classifier import classify_document_profile
from app.workers.ingestion.engines import Fingerprint
from app.workers.ingestion.offload import run_cpu
from app.workers.ingestion.storage import _read_object_bytes

MANIFEST_VERSION = 1
ENGINE_NAME = "docproc"
# The Python path's confidences (``pdf_engine.py``): a found table, an image with and
# without a known position.
TABLE_CONFIDENCE = 0.9
IMAGE_CONFIDENCE = 0.95
IMAGE_CONFIDENCE_NO_BBOX = 0.5
_PAGE_WARNINGS = frozenset({"page_read_failed", "analysis_failed"})
_DETECTORS = frozenset({"ruled", "whitespace"})
# Route reasons of services/docproc/README.md; anything else is counted as ``routed``.
ROUTE_REASONS = frozenset(
    {
        "table_low_confidence",
        "table_too_complex",
        "rotated_page",
        "page_too_complex",
        "form_content",
        "page_limit",
    }
)
_COUNTS = ("pages", "chars", "tables")
_HASHES = ("page_numbers", "text")

ObjectReader = Callable[..., bytes]


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("unexpected docproc extract manifest")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return _is_int(value) or isinstance(value, float)


def _checked_manifest(manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    _check(manifest.get("kind") == "extract" and manifest.get("version") == MANIFEST_VERSION)
    pages = manifest.get("pages")
    _check(isinstance(pages, list) and all(isinstance(page, dict) for page in pages))
    route = manifest.get("route")
    _check(isinstance(route, list) and all(isinstance(reason, str) for reason in route))
    return manifest


def extract_manifest_fingerprint(manifest: Mapping[str, Any]) -> Fingerprint:
    """The fingerprint docproc computed with the extract sink's rules (no text).

    A routed document raises ``DocprocError(<first route reason>)``, so shadow mode records
    the route reason as ``rust`` mode does instead of comparing a result nobody would use."""
    reason = route_reason(manifest)
    if reason is not None:
        raise DocprocError(reason)
    fingerprint = _checked_manifest(manifest).get("fingerprint")
    _check(isinstance(fingerprint, dict))
    counts = fingerprint.get("counts")
    hashes = fingerprint.get("hashes")
    _check(isinstance(counts, dict) and isinstance(hashes, dict))
    _check(all(_is_int(counts.get(name)) for name in _COUNTS))
    _check(all(isinstance(hashes.get(name), str) for name in _HASHES))
    return Fingerprint(
        counts={name: int(counts[name]) for name in _COUNTS},
        hashes={name: str(hashes[name]) for name in _HASHES},
    )


def route_reason(manifest: Mapping[str, Any]) -> str | None:
    """The first reason the service routes the document to the Python path, if any (a
    reason this build does not know is ``routed``, so metric labels stay bounded)."""
    route = _checked_manifest(manifest)["route"]
    if not route:
        return None
    return str(route[0]) if route[0] in ROUTE_REASONS else "routed"


def _bbox(value: object) -> BoundingBox | None:
    if value is None:
        return None
    _check(isinstance(value, list) and len(value) == 4 and all(map(_is_number, value)))
    x0, y0, x1, y1 = (float(v) for v in cast(list[float], value))
    return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)


def _dict(value: object) -> dict[str, Any]:
    _check(isinstance(value, dict))
    return cast(dict[str, Any], value)


def _list(value: object) -> list[Any]:
    _check(isinstance(value, list))
    return cast(list[Any], value)


def _text_block(raw: object, page_number: int) -> TextBlock | None:
    block = _dict(raw)
    text = block.get("text")
    _check(isinstance(text, str))
    normalized = cast(str, text).strip()
    bbox = _bbox(block.get("bbox"))
    if not normalized:
        return None
    return TextBlock(
        page_number=page_number, text=normalized, bbox=bbox, block_type="text", confidence=1.0
    )


def _table(raw: object, page_number: int) -> TableBlock:
    table = _dict(raw)
    rows = _list(table.get("rows"))
    _check(all(isinstance(row, list) and all(isinstance(c, str) for c in row) for row in rows))
    index, markdown = table.get("table_index"), table.get("markdown")
    _check(_is_int(index) and isinstance(markdown, str) and table.get("detector") in _DETECTORS)
    confidence = table.get("detector_confidence")
    _check(_is_number(confidence))
    stripped = [tuple(cell.strip() for cell in row) for row in rows]
    _check(bool(stripped) and table.get("row_count") == len(stripped))
    _check(table.get("col_count") == max(len(row) for row in stripped))
    cells = tuple(
        TableCell(row=r, col=c, text=text)
        for r, row in enumerate(stripped)
        for c, text in enumerate(row)
    )
    return TableBlock(
        page_number=page_number,
        table_index=int(cast(int, index)),
        row_count=len(stripped),
        col_count=int(table["col_count"]),
        cells=cells,
        markdown=cast(str, markdown),
        json_data=tuple(stripped),
        caption=None,
        confidence=(
            TABLE_CONFIDENCE if table["detector"] == "ruled" else float(cast(float, confidence))
        ),
        extraction_engine=ENGINE_NAME,
        bbox=_bbox(table.get("bbox")),
    )


def _image(raw: object, page_number: int) -> ImageBlock:
    bbox = _bbox(_dict(raw).get("bbox"))
    return ImageBlock(
        page_number=page_number,
        block_type="image",
        bbox=bbox,
        caption=None,
        confidence=IMAGE_CONFIDENCE if bbox is not None else IMAGE_CONFIDENCE_NO_BBOX,
    )


def _page(raw: object) -> PageExtractionResult:
    page = _dict(raw)
    number, warning = page.get("page_number"), page.get("warning")
    _check(_is_int(number) and (warning is None or warning in _PAGE_WARNINGS))
    _check(isinstance(page.get("requires_ocr"), bool) and _is_int(page.get("char_count")))
    numbers = ("width", "height", "text_coverage_ratio", "image_coverage_ratio")
    _check(all(_is_number(page.get(name)) for name in numbers))
    page_number = int(cast(int, number))
    blocks = [_text_block(item, page_number) for item in _list(page.get("text_blocks"))]
    return PageExtractionResult(
        page_number=page_number,
        text_blocks=[block for block in blocks if block is not None],
        table_blocks=[_table(item, page_number) for item in _list(page.get("tables"))],
        image_blocks=[_image(item, page_number) for item in _list(page.get("images"))],
        char_count=int(page["char_count"]),
        page_width=float(page["width"]),
        page_height=float(page["height"]),
        text_coverage_ratio=float(page["text_coverage_ratio"]),
        image_coverage_ratio=float(page["image_coverage_ratio"]),
        requires_ocr=bool(page["requires_ocr"]),
        warnings=[] if warning is None else [f"Page {page_number} extraction failed: {warning}"],
    )


def parse_extract_result(
    raw: bytes, manifest: Mapping[str, Any], *, min_chars_per_page: int
) -> ExtractionResult:
    """The stored result as the Python path's ``ExtractionResult`` (pages included), after
    checking it is the object the manifest describes (size, SHA-256, page numbers)."""
    _check(len(raw) == manifest.get("result_bytes"))
    _check(hashlib.sha256(raw).hexdigest() == manifest.get("result_sha256"))
    document = _dict(json.loads(raw))
    _check(document.get("version") == MANIFEST_VERSION and document.get("route") == [])
    _check(_is_int(document.get("page_count")) and _is_int(document.get("duration_ms")))
    warnings = _list(document.get("warnings"))
    _check(all(isinstance(warning, str) for warning in warnings))
    pages = [_page(item) for item in _list(document.get("pages"))]
    expected = [page.get("page_number") for page in manifest["pages"]]
    _check([page.page_number for page in pages] == expected)
    _check([p.page_number for p in pages] == list(range(1, len(pages) + 1)))
    summaries = [page.summary() for page in pages]
    usable = sum(1 for p in summaries if p.char_count > 0 or p.image_block_count > 0)
    return ExtractionResult(
        document_profile=classify_document_profile(
            summaries, min_chars_per_page=min_chars_per_page
        ),
        page_count=int(document["page_count"]),
        pages=pages,
        total_text_blocks=sum(p.text_block_count for p in summaries),
        total_table_blocks=sum(p.table_block_count for p in summaries),
        total_image_blocks=sum(p.image_block_count for p in summaries),
        warnings=[str(warning) for warning in warnings],
        extraction_engine=ENGINE_NAME,
        extraction_confidence=usable / len(summaries) if summaries else 0.0,
        duration_ms=int(document["duration_ms"]),
        page_summaries=summaries,
    )


async def convert_extract_manifest(
    manifest: Mapping[str, Any],
    *,
    bucket: str,
    result_key: str,
    min_chars_per_page: int,
    read: ObjectReader = _read_object_bytes,
) -> ExtractionResult:
    """Reads the result object the manifest points at and converts it (``rust`` mode).

    A routed document raises ``DocprocError(<first route reason>)`` (fall back to Python)
    before the object is read. The manifest must name the ``result_key`` this worker asked
    for, so a manifest can never point the worker at another object."""
    reason = route_reason(manifest)
    if reason is not None:
        raise DocprocError(reason)
    _check(manifest.get("result_key") == result_key)
    raw = await run_cpu(read, bucket=bucket, object_key=result_key)
    return await run_cpu(parse_extract_result, raw, manifest, min_chars_per_page=min_chars_per_page)
