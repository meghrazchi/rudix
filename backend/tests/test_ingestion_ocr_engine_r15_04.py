"""The OCR stage on the docproc engine (R15-04), through the real document task.

docproc answers ``/v1/ocr`` with a manifest (no text) through an ``httpx.MockTransport``
and the result object sits in the fake object storage under the requested result key; every
other operation still answers ``501``. ``rust`` uses the result, ``shadow`` compares
fingerprints, and a result that does not match its manifest falls back to Python.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from ingestion_golden_support import (
    IngestionEnv,
    ingestion_env,  # noqa: F401  (fixture)
)
from sqlalchemy import select
from test_ingestion_engine_stages_r15_03 import (
    _baseline,
    _docproc,
    _not_implemented,
    _outcomes,
    _process,
    _seed_pdf,
    _state,
)

from app.models.document import Document
from app.workers.ingestion.engines import sequence_hash


@pytest.fixture
def env(ingestion_env: IngestionEnv) -> IngestionEnv:  # noqa: F811
    return ingestion_env


def _python_fake_text(page: int) -> str:
    """What the ingestion fixture's Python OCR returns for a page."""
    return f"Scanned page {page} lists the travel reimbursement rules in detail."


def _ocr_document(pages: list[int], text: str | None) -> dict[str, Any]:
    return {
        "version": 1,
        "status": "completed",
        "languages": ["eng"],
        "dpi": 300,
        "duration_ms": 12,
        "avg_confidence": 0.0,
        "avg_tesseract_confidence": 0.93 if text is not None else None,
        "pages": [
            {
                "page_number": page,
                "status": "completed",
                "warning": None,
                "confidence": 0.0,
                "tesseract_confidence": 0.93 if text is not None else None,
                "char_count": 0,
                "duration_ms": 12,
                "text": _python_fake_text(page) if text is None else text,
            }
            for page in pages
        ],
        "source_sha256": "0" * 64,
        "options_digest": "0" * 16,
    }


def _serve_ocr(
    env: IngestionEnv,
    *,
    text: str | None = None,
    tamper: bool = False,
) -> Callable[[httpx.Request], httpx.Response]:
    """A docproc that answers OCR from a result it stores in the fake object storage."""
    stored: dict[str, bytes] = {}
    store = env.fakes.storage
    original = store.get_object

    def get_object(**kwargs: Any) -> dict[str, Any]:
        key = kwargs.get("Key")
        if key in stored:
            from ingestion_golden_support import _Body

            return {"Body": _Body(stored[key])}
        return original(**kwargs)

    store.get_object = get_object  # type: ignore[method-assign]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path != "/v1/ocr":
            return _not_implemented(request)
        body = json.loads(request.content)
        options = body["options"]
        document = _ocr_document(options["pages"], text)
        raw = json.dumps(document).encode()
        stored[options["result_key"]] = raw + (b" " if tamper else b"")
        pages = document["pages"]
        manifest = {
            "version": 1,
            "kind": "ocr",
            "result_key": options["result_key"],
            "result_sha256": hashlib.sha256(raw).hexdigest(),
            "result_bytes": len(raw),
            "reused": False,
            "status": "completed",
            "languages": ["eng"],
            "dpi": 300,
            "duration_ms": 12,
            "avg_confidence": 0.0,
            "avg_tesseract_confidence": document["avg_tesseract_confidence"],
            "pages": [{k: v for k, v in p.items() if k != "text"} for p in pages],
            "fingerprint": {
                "counts": {
                    "pages": len(pages),
                    "pages_completed": len(pages),
                    "pages_failed": 0,
                },
                "hashes": {
                    "page_numbers": sequence_hash(p["page_number"] for p in pages),
                    "statuses": sequence_hash(p["status"] for p in pages),
                    "text": sequence_hash(p["text"] for p in pages),
                },
            },
        }
        answer = {"request_id": body["request_id"], "operation": "ocr", "manifest": manifest}
        return httpx.Response(200, json=answer)

    return handler


async def _snapshot(env: IngestionEnv, document_id: Any) -> dict[str, Any]:
    async with env.factory() as session:
        document = (
            await session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
        return dict(document.ocr_quality_snapshot or {})


def test_rust_ocr_result_indexes_like_python(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline = _baseline(env)
    _docproc(monkeypatch, "rust", _serve_ocr(env))
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-rust-ocr")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == "indexed"
    assert state["chunks"] == baseline["chunks"]
    assert ("ocr", "rust", None) in _outcomes(state)
    snapshot = env.run_async(_snapshot(env, seeded.document_id))
    assert snapshot["status"] == "completed"
    assert snapshot["pages_completed"] == 1
    assert "avg_tesseract_confidence" not in snapshot


def test_rust_ocr_text_reaches_the_chunks(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = "Scanned appendix lists the warehouse inventory counts for March."
    _docproc(monkeypatch, "rust", _serve_ocr(env, text=text))
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-rust-ocr-text")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == "indexed"
    assert any(text in chunk[1] for chunk in state["chunks"])
    snapshot = env.run_async(_snapshot(env, seeded.document_id))
    assert snapshot["avg_tesseract_confidence"] == 0.93
    assert snapshot["page_confidences"][0]["tesseract_confidence"] == 0.93


def test_a_result_that_does_not_match_its_manifest_falls_back(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    baseline = _baseline(env)
    _docproc(monkeypatch, "rust", _serve_ocr(env, tamper=True))
    seeded = _seed_pdf(env)
    _process(env, seeded, "task-rust-ocr-bad")
    state = env.run_async(_state(env, seeded))
    assert state["status"] == "indexed"
    assert state["chunks"] == baseline["chunks"]
    assert ("ocr", "fallback", "bad_manifest") in _outcomes(state)


@pytest.mark.parametrize(("text", "outcome"), [(None, "match"), ("other text", "mismatch")])
def test_shadow_ocr_compares_fingerprints(
    env: IngestionEnv, monkeypatch: pytest.MonkeyPatch, text: str | None, outcome: str
) -> None:
    baseline = _baseline(env)
    _docproc(monkeypatch, "shadow", _serve_ocr(env, text=text))
    seeded = _seed_pdf(env)
    _process(env, seeded, f"task-shadow-ocr-{outcome}")
    state = env.run_async(_state(env, seeded))
    assert state["chunks"] == baseline["chunks"]
    record = next(e for e in state["docproc"] if e["stage"] == "ocr")
    assert record["outcome"] == outcome
    if outcome == "mismatch":
        assert record["differing"] == ["text"]
    assert text is None or text not in json.dumps(state["docproc"])
