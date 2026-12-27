"""The OCR steps of the extract stage: options, pictures, and the page limit."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.config import settings
from app.domains.documents.services.ocr_service import OcrDocumentResult, OcrPageResult
from app.workers.ingestion.stages import extract as extract_stage
from app.workers.ingestion.stages import ocr as ocr_stage


class _Stage:
    def __init__(self) -> None:
        self.current_stage = "extract"
        self.logged: list[tuple[str, str, dict[str, Any]]] = []
        self.emitted: list[dict[str, Any]] = []
        self.recorder = self

    def log_stage(self, stage: str, status: str, **fields: Any) -> None:
        self.logged.append((stage, status, fields))

    async def emit_stage(self, **fields: Any) -> None:
        self.emitted.append(fields)


def _document(**values: Any) -> Any:
    return SimpleNamespace(**{"ocr_languages_override": None, "language": "fa", **values})


def _answer(calls: list[tuple[Any, ...]], pictures: list[dict[str, Any]]) -> Any:
    def run_ocr(content: Any, pages: list[int], **options: Any) -> OcrDocumentResult:
        calls.append((content, pages, options))
        found = [OcrPageResult(n, "", [], "completed", pictures=pictures) for n in pages]
        return OcrDocumentResult("completed", found, 5, ["fas"])

    return run_ocr


async def test_pictures_are_read_with_the_languages_of_the_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[Any, ...]] = []
    ctx: Any = _Stage()
    monkeypatch.setattr(extract_stage, "run_ocr", _answer(calls, [{"bbox": [0, 0, 1, 1]}]))
    monkeypatch.setattr(ocr_stage, "choose_recognizer", lambda _: "tesseract")
    assert await extract_stage._read_pictures(ctx, _document(), tmp_path, []) is None
    assert ctx.current_stage == "extract" and calls == []
    result = await extract_stage._read_pictures(ctx, _document(), tmp_path, [2, 5])
    ((content, pages, options),) = calls
    assert (content, pages) == (tmp_path, [2, 5]) and result.duration_ms == 5
    assert options["languages"].startswith("fas") and options["pictures"]
    assert options["recognizer"] == "tesseract" and not options["fixed_languages"]
    ((stage, _, fields),) = ctx.logged
    assert stage == "ocr_pictures" and fields["ocr_pictures_with_text"] == 2


async def test_pages_beyond_the_limit_are_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stored: list[dict[str, Any]] = []

    async def persist(_ctx: Any, _document: Any, _result: Any, snapshot: dict[str, Any]) -> None:
        stored.append(snapshot)

    monkeypatch.setattr(ocr_stage, "_persist_quality", persist)
    monkeypatch.setattr(settings, "ocr_max_pages", 2)
    monkeypatch.setattr(settings, "ingest_ocr_engine", "python")
    ctx: Any = _Stage()
    calls: list[tuple[Any, ...]] = []
    detection = SimpleNamespace(ocr_candidate_pages=[1, 2, 3, 4, 5], mode="full")
    document = _document(ocr_languages_override="deu")
    await ocr_stage.run_ocr_step(
        ctx, document, tmp_path, detection, "deu", ocr_fn=_answer(calls, [])
    )
    assert calls[0][2]["fixed_languages"] and calls[0][2]["max_pages"] == 2
    warning = "3 pages without text were not recognized (OCR_MAX_PAGES)"
    assert stored[0]["warnings"] == [warning] == ctx.emitted[-1]["outputs"]["warnings"]
