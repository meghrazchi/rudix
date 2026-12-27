"""Page workers give the in-process result on the parity corpus, and fall back to it."""

from __future__ import annotations

import io
import json
import os
import resource
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.core.config import settings
from app.domains.documents.extraction.extraction_service import (
    stream_document as stream_in_process,
)
from app.domains.documents.services import ocr_service
from app.domains.documents.services.ocr_service import is_unpainted, recognize_page
from app.domains.documents.services.ocr_service import run_ocr as run_ocr_in_process
from app.workers.ingestion.errors import DocumentPipelineTransientError
from app.workers.ingestion.page_workers import child, codec, entry, run
from app.workers.ingestion.page_workers.pool import PageLost, PagesCancelled
from app.workers.ingestion.page_workers.process import (
    OPEN_FAILED,
    PageWorkersUnavailable,
    child_env,
)

FILES = Path(__file__).parent / "fixtures" / "docproc_corpus" / "files"
SCANS = {
    "scan_en_3p.pdf": "eng",
    "scan_de_1p.pdf": "deu",
    "mixed_native_scan_3p.pdf": "eng",
    "large_scan_12p.pdf": "eng",
}
PDFS = [
    "large_text_200p.pdf",
    "layout_tables_2p.pdf",
    "layout_multicolumn_2p.pdf",
    "mixed_native_scan_3p.pdf",
    "text_en_3p.pdf",
    "text_fr_2p.pdf",
    "hostile_page_bomb.pdf",
]


def _tesseract_available() -> bool:
    try:
        fitz.get_tessdata()
    except Exception:
        return False
    return True


needs_tesseract = pytest.mark.skipif(
    not _tesseract_available(), reason="Tesseract language data not installed"
)


@pytest.fixture(autouse=True)
def _parallel(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "ingest_temp_dir", str(tmp_path))
    monkeypatch.setattr(settings, "ingest_page_workers", 2)
    monkeypatch.setattr(settings, "ingest_cpu_budget", 2)
    monkeypatch.setattr(settings, "ingest_pdf_parallel_min_pages", 2)
    monkeypatch.setattr(settings, "ingest_pdf_batch_pages", 1)


@pytest.fixture
def paths(monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, str], int]:
    """Pages counted per kind and path."""
    counted: dict[tuple[str, str], int] = {}

    def record(kind: str, path: str, pages: int) -> None:
        if pages:
            counted[kind, path] = counted.get((kind, path), 0) + pages

    monkeypatch.setattr(run, "record_ingest_pages", record)
    return counted


def _without_duration(value: Any) -> dict[str, Any]:
    return {k: v for k, v in vars(value).items() if k != "duration_ms"}


@needs_tesseract
@pytest.mark.parametrize("name", sorted(SCANS))
def test_parallel_ocr_equals_in_process_ocr(name: str, paths: dict[tuple[str, str], int]) -> None:
    path = FILES / name
    with fitz.open(path) as document:
        pages = list(range(1, document.page_count + 1))
    expected = run_ocr_in_process(path, pages, languages=SCANS[name], dpi=300)
    actual = run.run_ocr(path, pages, languages=SCANS[name], dpi=300)
    assert _without_duration(actual) == _without_duration(expected)
    where = "parallel" if len(pages) > 1 else "in_process"
    assert paths == {("ocr", where): len(pages)}


@pytest.mark.parametrize("name", PDFS)
def test_parallel_extraction_equals_in_process(
    name: str, paths: dict[tuple[str, str], int]
) -> None:
    results, pages = [], []
    for stream in (
        stream_in_process(FILES / name, file_type="pdf"),
        run.stream_document(FILES / name, file_type="pdf"),
    ):
        with stream:
            pages.append(list(stream.pages()))
            result = stream.result()
        snapshot = json.loads(json.dumps(vars(result), default=lambda o: vars(o)))
        snapshot.pop("duration_ms", None)
        snapshot.get("extraction_snapshot", {}).pop("duration_ms", None)
        results.append(snapshot)
    assert pages[0] == pages[1]
    assert results[0] == results[1]
    assert paths == {("pdf", "parallel" if len(pages[0]) > 1 else "in_process"): len(pages[0])}


def test_other_file_types_and_bytes_stay_in_process(paths: dict[tuple[str, str], int]) -> None:
    assert list(run.stream_document(FILES / "txt_utf8.txt", file_type="txt").pages())
    content = (FILES / "text_en_3p.pdf").read_bytes()
    with run.stream_document(content, file_type="pdf") as stream:
        assert len(list(stream.pages())) == 3
    assert paths == {}


def test_small_documents_and_a_budget_of_one_stay_in_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert run.plan(1) is None
    assert run.plan(9) == run.Plan(workers=2, budget=2)
    monkeypatch.setattr(settings, "ingest_cpu_budget", 1)
    assert run.plan(9) is None
    monkeypatch.setattr(settings, "ingest_page_workers", 1)
    assert run.plan(9) is None


def _pool(results: list[dict[str, Any]], error: Exception | None = None) -> Any:
    def results_then_error(*_: Any, **__: Any) -> Iterator[dict[str, Any]]:
        yield from results
        if error is not None:
            raise error

    return results_then_error


OCR_JOB = ocr_service.OcrJob(["eng"], 300)


def _recognized(number: int) -> ocr_service.OcrPageResult:
    return ocr_service.OcrPageResult(number, f"text {number}", ["eng"], "completed", None, 0.5)


def _fake_recognize(_: Any, number: int, **__: Any) -> ocr_service.OcrPageResult:
    return _recognized(number)


@pytest.mark.parametrize("done", [0, 1])
def test_ocr_falls_back_to_this_process(
    monkeypatch: pytest.MonkeyPatch, paths: dict[tuple[str, str], int], done: int
) -> None:
    monkeypatch.setattr(ocr_service, "recognize_page", _fake_recognize)
    first = [codec.encode_ocr_page(_recognized(n)) for n in range(1, done + 1)]
    monkeypatch.setattr(run, "_ocr_pool", _pool(first, PageWorkersUnavailable("no")))
    result = run.run_ocr(FILES / "scan_en_3p.pdf", [1, 2, 3])
    assert [p.text for p in result.pages] == ["text 1", "text 2", "text 3"]
    assert sum(paths.values()) == 3 and paths["ocr", "in_process"] == 3 - done


def test_parallel_ocr_stops_when_the_stage_is_cancelled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = [codec.encode_ocr_page(_recognized(1))]
    with monkeypatch.context() as patch:
        patch.setattr(run, "_ocr_pool", _pool(first, PagesCancelled()))
        assert len(run.run_ocr(FILES / "scan_en_3p.pdf", [1, 2, 3]).pages) == 1
    cancelled = threading.Event()
    cancelled.set()
    result = run.run_ocr(FILES / "scan_en_3p.pdf", [1, 2, 3], cancelled=cancelled)
    assert result.pages == []
    monkeypatch.setattr(ocr_service, "recognize_page", _fake_recognize)
    result = run_ocr_in_process(FILES / "scan_en_3p.pdf", [1, 2, 3], cancelled=cancelled)
    assert result.pages == []


def test_extraction_continues_in_this_process_after_the_pool_is_gone(
    monkeypatch: pytest.MonkeyPatch, paths: dict[tuple[str, str], int]
) -> None:
    path = FILES / "text_en_3p.pdf"
    with stream_in_process(path, file_type="pdf") as stream:
        expected = list(stream.pages())
    first = [codec.encode_pdf_page((expected[0], None))]
    monkeypatch.setattr(run.ParallelPdfStream, "_pool", _pool(first, PageWorkersUnavailable("no")))
    with run.stream_document(path, file_type="pdf") as stream:
        assert list(stream.pages()) == expected
    assert paths == {("pdf", "parallel"): 1, ("pdf", "in_process"): 2}


def test_a_cancelled_extraction_ends_its_step() -> None:
    with run.ParallelPdfStream(FILES / "text_en_3p.pdf") as stream:
        stream.cancel()
        with pytest.raises(PagesCancelled):
            list(stream.pages())


def test_a_lost_page_fails_the_stage_as_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    """The normal retry applies; no result without the page's text is ever returned."""
    first = [codec.encode_ocr_page(_recognized(1))]
    monkeypatch.setattr(run, "_ocr_pool", _pool(first, PageLost(2, "crashed")))
    with pytest.raises(DocumentPipelineTransientError) as ocr:
        run.run_ocr(FILES / "scan_en_3p.pdf", [1, 2, 3])
    monkeypatch.setattr(run.ParallelPdfStream, "_pool", _pool([], PageLost(2, "crashed")))
    with (
        run.stream_document(FILES / "text_en_3p.pdf", file_type="pdf") as stream,
        pytest.raises(DocumentPipelineTransientError) as pdf,
    ):
        list(stream.pages())
    details = [error.value.error_details for error in (ocr, pdf)]
    assert [(d["stage"], d["code"], d["retryable"]) for d in details] == [
        ("ocr", "PAGE_WORKER_LOST", True),
        ("extract", "PAGE_WORKER_LOST", True),
    ]
    assert str(ocr.value) == "The process of page 2 ended twice (crashed)"


@pytest.mark.parametrize(("reason", "level"), [("unavailable", "warning"), (OPEN_FAILED, "info")])
def test_a_file_that_cannot_be_opened_is_not_reported_as_missing_workers(
    monkeypatch: pytest.MonkeyPatch, reason: str, level: str
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(run, "record_page_worker_lost", lambda *labels: seen.append(labels))
    for name in ("info", "warning"):
        monkeypatch.setattr(
            run.logger, name, lambda event, name=name, **f: seen.append((name, f["document_id"]))
        )
    with run.page_log_ids(document_id="d", organization_id="o", run_id="r"):
        run._unavailable("pdf", PageWorkersUnavailable("E", reason), run._log_ids.get())
    assert seen == [("pdf", reason), (level, "d")] and dict(run._log_ids.get()) == {}


def test_pools_get_the_ids_of_the_stage() -> None:
    chosen = run.Plan(workers=2, budget=2)
    ids = {"document_id": "d", "organization_id": "o", "run_id": "r"}
    with run.page_log_ids(**ids):
        ocr = run._ocr_pool(FILES / "scan_en_3p.pdf", [1, 2], OCR_JOB, None, chosen)
        stream = run.ParallelPdfStream(FILES / "text_en_3p.pdf")
    # The pages are requested from a thread without the context of the stage.
    with stream:
        assert ocr._log_ids == ids and stream._pool(3, 1, chosen)._log_ids == ids


def test_pages_have_no_time_limit_by_default() -> None:
    """The child still ends itself after the longest task, for an orphan outside Linux."""
    chosen = run.Plan(workers=2, budget=2)
    ocr = run._ocr_pool(FILES / "scan_en_3p.pdf", [1, 2], OCR_JOB, None, chosen)
    with run.ParallelPdfStream(FILES / "text_en_3p.pdf") as stream:
        pdf = stream._pool(3, 1, chosen)
    for pool in (ocr, pdf):
        assert pool._timed_out_page is None and pool._job["page_timeout_seconds"] == 1620


def test_a_configured_time_limit_makes_failed_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ingest_ocr_page_timeout_seconds", 60)
    monkeypatch.setattr(settings, "ingest_pdf_page_timeout_seconds", 90)
    chosen = run.Plan(workers=2, budget=2)
    pool = run._ocr_pool(FILES / "scan_en_3p.pdf", [1, 2], OCR_JOB, None, chosen)
    assert pool._timed_out_page is not None and pool._job["page_timeout_seconds"] == 60
    page = codec.decode_ocr_page(pool._timed_out_page(2))
    assert page.status == "failed" and page.warning == "OCR failed on page 2: page timed out"
    stream = run.ParallelPdfStream(FILES / "text_en_3p.pdf")
    with stream:
        pdf = stream._pool(3, 1, chosen)
    assert pdf._timed_out_page is not None and pdf._job["page_timeout_seconds"] == 90
    outcome = codec.decode_pdf_page(pdf._timed_out_page(2))
    assert outcome[1] == "Page 2 extraction failed: page timed out"
    assert outcome[0].page_number == 2 and outcome[0].text_blocks == []


# --- The child, run in this process -----------------------------------------------------


def _serve(*lines: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    requests = io.BytesIO(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
    replies = io.BytesIO()
    code = child.serve(requests, replies)
    return code, [json.loads(line) for line in replies.getvalue().splitlines()]


def _job(kind: str, name: str, **values: Any) -> dict[str, Any]:
    job = {"kind": kind, "path": str(FILES / name), "page_timeout_seconds": 60}
    return {**job, "max_rss_mb": 100_000, "ocr": asdict(OCR_JOB), "options": {}, **values}


def test_child_answers_batches_until_the_input_ends() -> None:
    code, replies = _serve(_job("pdf", "text_en_3p.pdf"), {"pages": [1, 2]}, {"pages": [3]})
    assert code == 0 and replies[0] == {"ready": True}
    pages = [p["page"]["page_number"] for reply in replies[1:] for p in reply["pages"]]
    assert pages == [1, 2, 3] and not any(reply["last"] for reply in replies[1:])
    assert signal.getitimer(signal.ITIMER_REAL) == (0.0, 0.0)


def test_the_time_limit_applies_to_each_page_of_a_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    armed: list[float] = []
    monkeypatch.setattr(child.signal, "setitimer", lambda _, seconds: armed.append(seconds))
    _serve(_job("pdf", "text_en_3p.pdf", page_timeout_seconds=7), {"pages": [1, 2, 3]})
    # Off after the start; then one timer per page; off while waiting for the next batch.
    assert armed == [0, 7, 7, 7, 0]


def test_child_keeps_tables_boxes_and_images() -> None:
    name = "layout_tables_2p.pdf"
    _, replies = _serve(_job("pdf", name), {"pages": [1, 2]})
    with stream_in_process(FILES / name, file_type="pdf") as stream:
        expected = list(stream.pages())
    assert [codec.decode_pdf_page(p)[0] for p in replies[1]["pages"]] == expected
    assert any(page.table_blocks for page in expected)


def test_child_recognizes_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr_service, "recognize_page", _fake_recognize)
    code, replies = _serve(_job("ocr", "scan_en_3p.pdf"), {"pages": [2]})
    assert code == 0 and codec.decode_ocr_page(replies[1]["pages"][0]) == _recognized(2)


def test_child_ends_after_the_batch_that_passed_the_memory_limit() -> None:
    job = _job("pdf", "text_en_3p.pdf", max_rss_mb=1)
    code, replies = _serve(job, {"pages": [1]}, {"pages": [2]})
    assert code == 0 and len(replies) == 2 and replies[1]["last"]


def test_child_reports_only_the_class_of_an_open_error() -> None:
    code, replies = _serve(_job("ocr", "hostile_garbage.pdf"))
    assert code == 1 and set(replies[0]) == {"error"} and " " not in replies[0]["error"]
    assert child.serve(io.BytesIO(), io.BytesIO()) == 0


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_peak_memory_units(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str) -> None:
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(child, "_PROC_STATUS", tmp_path / "missing")
    from_rusage = child.peak_rss_mb()
    assert from_rusage > 0
    status = tmp_path / "status"
    monkeypatch.setattr(child, "_PROC_STATUS", status)
    status.write_text("Name:\tpython\n")
    assert child.peak_rss_mb() == pytest.approx(from_rusage, rel=0.5)
    status.write_text("Name:\tpython\nVmHWM:\t  7168 kB\n")
    assert child.peak_rss_mb() == 7


@pytest.mark.skipif(sys.platform != "linux", reason="ru_maxrss is inherited on Linux only")
def test_a_large_parent_does_not_count_as_memory_of_the_child() -> None:
    ballast = bytearray(400 * 1024 * 1024)
    ballast[::4096] = b"x" * len(range(0, len(ballast), 4096))
    code = "from app.workers.ingestion.page_workers import child; print(child.peak_rss_mb())"
    done = subprocess.run(
        [sys.executable, "-c", code], env=child_env(), capture_output=True, text=True, check=True
    )
    parent = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    assert float(done.stdout.split()[-1]) < parent - 200


@pytest.mark.parametrize("error", [None, BrokenPipeError()])
def test_child_main_replies_on_the_original_standard_output(
    monkeypatch: pytest.MonkeyPatch, error: Exception | None
) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(entry.signal, "signal", lambda *a: calls.append(a))
    monkeypatch.setattr(entry.signal, "setitimer", lambda *a: calls.append(a))
    monkeypatch.setattr(entry.resource, "setrlimit", lambda *a: calls.append(a))
    monkeypatch.setattr(entry.os, "dup2", lambda *a: calls.append(a))
    reader, writer = os.pipe()
    monkeypatch.setattr(entry.os, "dup", lambda _: writer)

    def fake_serve(_: Any, replies: Any) -> int:
        replies.write(b"hello\n")
        replies.flush()
        if error is not None:
            raise error
        return 0

    monkeypatch.setattr(child, "serve", fake_serve)
    monkeypatch.setattr(sys, "argv", ["entry", str(os.getppid())])
    monkeypatch.setattr(entry.sys, "platform", "darwin")
    assert entry.main() == 0
    assert os.read(reader, 10) == b"hello\n"
    os.close(reader)
    assert (signal.SIGALRM, signal.SIG_DFL) in calls and (2, 1) in calls


def test_linux_kills_a_child_with_its_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[int, ...]] = []
    library = SimpleNamespace(prctl=lambda *args: calls.append(args))
    monkeypatch.setattr(entry.ctypes, "CDLL", lambda _: library)
    monkeypatch.setattr(entry.sys, "platform", "linux")
    assert entry.end_with_parent(os.getppid())
    assert calls == [(1, signal.SIGKILL, 0, 0, 0)]


def test_a_child_whose_parent_is_gone_already_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(entry.sys, "platform", "darwin")
    monkeypatch.setattr(sys, "argv", ["entry", str(os.getpid())])  # not this one's parent
    monkeypatch.setattr(child, "serve", lambda *_: pytest.fail("served"))
    assert entry.main() == 0


# --- Unpainted pages ------------------------------------------------------------------


@needs_tesseract
def test_an_unpainted_page_has_the_result_of_its_recognition(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = fitz.open()
    document.new_page()
    assert is_unpainted(document[0])
    skipped = recognize_page(document, 1, languages=["eng"], dpi=300)
    monkeypatch.setattr(ocr_service, "is_unpainted", lambda _: False)
    assert recognize_page(document, 1, languages=["eng"], dpi=300) == skipped
    assert skipped.status == "completed" and skipped.text == ""


@pytest.mark.parametrize(("count", "where"), [(1, "in_process"), (3, "parallel")])
def test_unpainted_pages_need_no_language_data(
    count: int, where: str, tmp_path: Path, paths: dict[tuple[str, str], int]
) -> None:
    """Runs both paths on machines without Tesseract language data too."""
    path = tmp_path / "blank.pdf"
    with fitz.open() as document:
        for _ in range(count):
            document.new_page()
        document.save(path)
    result = run.run_ocr(path, list(range(1, count + 1)), languages="eng", dpi=300)
    assert [(p.page_number, p.status, p.text) for p in result.pages] == [
        (number, "completed", "") for number in range(1, count + 1)
    ]
    assert paths == {("ocr", where): count}


def test_painted_pages_are_never_skipped() -> None:
    document = fitz.open()
    for _ in range(4):
        document.new_page()
    document[0].insert_text((72, 72), "text")
    document[1].draw_line((10, 10), (90, 90))
    document[2].add_freetext_annot(fitz.Rect(10, 10, 90, 90), "note")
    widget = fitz.Widget()
    widget.field_type, widget.field_name = fitz.PDF_WIDGET_TYPE_TEXT, "name"
    widget.rect = fitz.Rect(10, 10, 90, 90)
    document[3].add_widget(widget)
    assert [is_unpainted(document[i]) for i in range(4)] == [False] * 4
    with fitz.open(FILES / "scan_en_3p.pdf") as scan:
        assert not is_unpainted(scan[0])
