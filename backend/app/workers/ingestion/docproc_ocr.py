"""docproc ``/v1/ocr`` manifests (R15-04): the shadow fingerprint and the ``rust`` result.

The service returns a manifest without text (page numbers, statuses, confidences, the
fingerprint, and where the full result is) and writes the result, page text included, to
the ``result_key`` the worker asked for (``<prefix>/docproc/<version>/ocr-<engine>.json``,
removed with the document's other objects). ``rust`` mode reads that object, checks its size
and SHA-256 against the manifest, and turns it into the ``OcrDocumentResult`` the Python
path returns; ``shadow`` mode only reads the fingerprint. Anything unexpected raises
``ValueError``, which the engine switch records as ``bad_manifest`` and answers with the
Python path.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any, Literal, cast

from app.domains.documents.services.ocr_service import OcrDocumentResult, OcrPageResult
from app.workers.ingestion.engines import Fingerprint
from app.workers.ingestion.offload import run_cpu
from app.workers.ingestion.storage import _read_object_bytes

MANIFEST_VERSION = 1
_DOCUMENT_STATUSES = frozenset({"completed", "partial", "failed", "skipped"})
_PAGE_STATUSES = frozenset({"completed", "failed"})
_COUNTS = ("pages", "pages_completed", "pages_failed")
_HASHES = ("page_numbers", "statuses", "text")

ObjectReader = Callable[..., bytes]


def _check(condition: bool) -> None:
    if not condition:
        raise ValueError("unexpected docproc OCR manifest")


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return _is_int(value) or isinstance(value, float)


def _checked_manifest(manifest: Mapping[str, Any]) -> Mapping[str, Any]:
    _check(manifest.get("kind") == "ocr" and manifest.get("version") == MANIFEST_VERSION)
    pages = manifest.get("pages")
    _check(isinstance(pages, list) and all(isinstance(page, dict) for page in pages))
    return manifest


def ocr_manifest_fingerprint(manifest: Mapping[str, Any]) -> Fingerprint:
    """The fingerprint docproc computed with ``ocr_fingerprint``'s rules (no text)."""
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


def _warning(number: object, code: str) -> str:
    """The Python path's warning wording around the service's fixed code (the Python text
    after the colon is the exception message, which the service never sends)."""
    if code == "pdf_open_failed":
        return f"PDF open failed: {code}"
    return f"OCR failed on page {number}: {code}"


def _page(raw: object, languages: list[str]) -> OcrPageResult:
    _check(isinstance(raw, dict))
    page = cast(dict[str, Any], raw)
    number, status, text = page.get("page_number"), page.get("status"), page.get("text")
    warning, confidence = page.get("warning"), page.get("confidence")
    _check(_is_int(number) and status in _PAGE_STATUSES and isinstance(text, str))
    _check(warning is None or isinstance(warning, str))
    _check(_is_number(confidence))
    tesseract = page.get("tesseract_confidence")
    _check(tesseract is None or _is_number(tesseract))
    return OcrPageResult(
        page_number=int(cast(int, number)),
        text=cast(str, text),
        languages=list(languages),
        status=cast(Literal["completed", "failed"], status),
        warning=None if warning is None else _warning(number, warning),
        confidence=float(cast(float, confidence)),
        tesseract_confidence=None if tesseract is None else float(tesseract),
    )


def parse_ocr_result(raw: bytes, manifest: Mapping[str, Any]) -> OcrDocumentResult:
    """The stored result as the Python path's ``OcrDocumentResult``, after checking it is
    the object the manifest describes (size, SHA-256, page numbers, statuses)."""
    _check(len(raw) == manifest.get("result_bytes"))
    _check(hashlib.sha256(raw).hexdigest() == manifest.get("result_sha256"))
    document = json.loads(raw)
    _check(isinstance(document, dict) and document.get("version") == MANIFEST_VERSION)
    languages = document.get("languages")
    _check(isinstance(languages, list) and all(isinstance(code, str) for code in languages))
    status = document.get("status")
    _check(status in _DOCUMENT_STATUSES and _is_int(document.get("duration_ms")))
    pages_raw = document.get("pages")
    _check(isinstance(pages_raw, list))
    pages = [_page(item, languages) for item in pages_raw]
    expected = [(p.get("page_number"), p.get("status")) for p in manifest["pages"]]
    _check([(p.page_number, p.status) for p in pages] == expected)
    average = document.get("avg_confidence")
    _check(average is None or _is_number(average))
    tesseract_average = document.get("avg_tesseract_confidence")
    _check(tesseract_average is None or _is_number(tesseract_average))
    return OcrDocumentResult(
        status=cast(Literal["completed", "partial", "failed", "skipped"], status),
        pages=pages,
        duration_ms=int(document["duration_ms"]),
        languages=list(languages),
        avg_confidence=None if average is None else float(average),
        avg_tesseract_confidence=(None if tesseract_average is None else float(tesseract_average)),
    )


async def convert_ocr_manifest(
    manifest: Mapping[str, Any],
    *,
    bucket: str,
    result_key: str,
    read: ObjectReader = _read_object_bytes,
) -> OcrDocumentResult:
    """Reads the result object the manifest points at and converts it (``rust`` mode).

    The manifest must name the ``result_key`` this worker asked for, so a manifest can never
    point the worker at another object."""
    _checked_manifest(manifest)
    _check(manifest.get("result_key") == result_key)
    raw = await run_cpu(read, bucket=bucket, object_key=result_key)
    return parse_ocr_result(raw, manifest)
