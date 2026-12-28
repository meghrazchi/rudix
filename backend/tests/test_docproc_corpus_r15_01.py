"""Parity corpus and golden outputs of the Python ingestion implementation (R15-01).

The committed files, manifest, and golden outputs are the contract the Rust service must
reproduce (R15-04 to R15-06). These tests keep them honest: the manifest matches the files,
the golden outputs are what the current Python code produces, and the corpus covers every
input class the plan lists.
"""

from __future__ import annotations

import difflib
import json
import shutil
from pathlib import Path
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from scripts import build_docproc_corpus as cli
from scripts.docproc_corpus.builder import (
    OCR_LANGUAGE_CODES,
    build_files,
    write_corpus,
)
from scripts.docproc_corpus.golden import compute_golden, runtime_params, sha256_hex
from scripts.docproc_corpus.manifest import (
    CORPUS_DIR,
    load_golden,
    load_manifest,
    verify_manifest,
)

MANIFEST = load_manifest()
FILES = {record["name"]: record for record in MANIFEST["files"]}
OCR_FILES = sorted(name for name, record in FILES.items() if "ocr" in record["tags"])
NON_OCR_FILES = sorted(set(FILES) - set(OCR_FILES))
OCR_SIMILARITY = 0.9


def _tesseract_available() -> bool:
    try:
        fitz.get_tessdata()
    except Exception:
        return False
    return True


needs_tesseract = pytest.mark.skipif(
    not _tesseract_available(), reason="Tesseract language data not installed"
)


def _golden_of(name: str, directory: Path = CORPUS_DIR / "files") -> dict[str, Any]:
    record = FILES[name]
    return compute_golden(
        directory / name,
        file_type=record["file_type"],
        tags=tuple(record["tags"]),
        ocr_languages=record["ocr_languages"],
    )


@pytest.fixture(autouse=True)
def _pin_segment_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep an environment override of the segment size from failing the parity tests."""
    from app.core.config import settings

    monkeypatch.setattr(
        settings, "ingest_text_segment_chars", MANIFEST["params"]["text_segment_chars"]
    )


def _tags(*tags: str) -> list[str]:
    return sorted(n for n, r in FILES.items() if set(tags) <= set(r["tags"]))


def test_manifest_matches_files_and_golden() -> None:
    assert verify_manifest() == []
    assert MANIFEST["params"] == runtime_params()


def test_corpus_covers_the_input_classes_of_the_plan() -> None:
    languages = {FILES[n]["language"] for n in _tags("text_pdf")}
    assert languages == {"en", "de", "es", "fr"}
    scanned = {FILES[n]["language"] for n in _tags("scanned_pdf")}
    assert scanned == {"en", "de", "es", "fr"}
    assert {FILES[n]["ocr_languages"] for n in _tags("scanned_pdf")} == set(
        OCR_LANGUAGE_CODES.values()
    )
    assert _tags("tables") == ["docx_tables_links.docx", "layout_tables_2p.pdf"]
    assert _tags("multi_column") == ["layout_multicolumn_2p.pdf"]
    assert _tags("links") == ["docx_tables_links.docx"]
    assert len(_tags("large")) == 2
    assert len(_tags("encoding")) >= 5
    assert len(_tags("hostile")) >= 8
    assert {FILES[n]["file_type"] for n in FILES} == {"pdf", "docx", "txt"}


def test_large_text_pdf_has_two_hundred_pages() -> None:
    golden = load_golden("large_text_200p.pdf")
    assert len(golden["extraction"]["pages"]) == 200
    assert golden["advanced"]["page_count"] == 200
    assert "text" not in golden["extraction"]["pages"][0]


@pytest.mark.parametrize("name", NON_OCR_FILES)
def test_golden_matches_current_python_output(name: str) -> None:
    assert _golden_of(name) == load_golden(name)


@needs_tesseract
@pytest.mark.parametrize("name", OCR_FILES)
def test_ocr_golden_matches_within_threshold(name: str) -> None:
    fresh, stored = _golden_of(name), load_golden(name)
    assert fresh["ocr"]["status"] == stored["ocr"]["status"]
    assert fresh["ocr"]["candidate_pages"] == stored["ocr"]["candidate_pages"]
    for new_page, old_page in zip(fresh["ocr"]["pages"], stored["ocr"]["pages"], strict=True):
        ratio = difflib.SequenceMatcher(None, new_page["text"], old_page["text"]).ratio()
        assert ratio >= OCR_SIMILARITY, name
    if fresh["ocr"] == stored["ocr"]:
        assert fresh["downstream"] == stored["downstream"]
    assert fresh["extraction"] == stored["extraction"]
    assert fresh["advanced"] == stored["advanced"]


def test_scanned_files_have_no_native_text_and_ocr_text() -> None:
    for name in _tags("scanned_pdf"):
        golden = load_golden(name)
        assert all(p["char_count"] == 0 for p in golden["extraction"]["pages"]), name
        assert golden["advanced"]["document_profile"] == "scanned", name
        assert golden["ocr"]["status"] == "completed", name
        assert all(len(p["text"]) > 100 for p in golden["ocr"]["pages"]), name
        assert golden["downstream"]["language"]["code"] == FILES[name]["language"], name


def test_mixed_document_ocrs_only_the_image_page() -> None:
    golden = load_golden("mixed_native_scan_3p.pdf")
    assert golden["ocr"]["candidate_pages"] == [2]
    assert golden["advanced"]["document_profile"] == "mixed"
    pages = golden["downstream"]["pages"]
    assert [p["char_count"] > 100 for p in pages] == [True, True, True]


def test_table_golden_records_markdown_tables() -> None:
    golden = load_golden("layout_tables_2p.pdf")
    tables = [t for page in golden["advanced"]["pages"] for t in page["tables"]]
    assert [(t["rows"], t["cols"]) for t in tables] == [(5, 4), (6, 4)]
    assert tables[0]["markdown"].startswith("| Region | Orders | Late | Refunds |")
    assert golden["advanced"]["total_table_blocks"] == 2


def test_docx_golden_keeps_table_rows_as_pipe_text() -> None:
    pages = load_golden("docx_tables_links.docx")["extraction"]["pages"]
    assert any("Item | Count | Zone" in p["text"] for p in pages)


def test_dlp_golden_counts_every_category_without_values() -> None:
    dlp = load_golden("txt_pii.txt")["downstream"]["dlp"]
    assert dlp["action"] == "quarantine"
    assert {f["category"]: f["count"] for f in dlp["findings"]} == {
        "ssn": 2,
        "credit_card": 2,
        "email_address": 2,
        "phone_number": 2,
        "iban": 2,
    }
    assert "billing@" not in json.dumps(load_golden("txt_pii.txt")["downstream"]["dlp"])


def test_normalization_golden_records_cleaning_stats() -> None:
    cleaning = load_golden("txt_controls.txt")["downstream"]["cleaning"]
    assert cleaning["null_bytes_removed"] == 1
    assert cleaning["pages_modified"] == 1


@pytest.mark.parametrize("name", ["latin1", "cp1252", "utf16", "utf8_bom", "utf8"])
def test_text_in_other_encodings_is_complete(name: str) -> None:
    text = load_golden(f"txt_{name}.txt")["extraction"]["pages"][0]["text"]
    assert "\ufffd" not in text and "\x00" not in text and "\ufeff" not in text


def test_hostile_files_fail_safely_or_are_recorded() -> None:
    for name in ("hostile_garbage.pdf", "hostile_empty.pdf", "hostile_empty.docx"):
        error = load_golden(name)["extraction"]["error"]
        assert error["type"] == "ValueError"
        assert "/" not in error["message"]
    bomb = load_golden("hostile_zip_bomb.docx")["extraction"]["error"]
    assert bomb["type"] == "ArchiveLimitError"
    assert load_golden("hostile_encrypted.pdf")["advanced"]["document_profile"] == "encrypted"
    for name in ("txt_whitespace_only.txt", "hostile_empty.txt"):
        error = load_golden(name)["extraction"]["error"]
        assert error["message"] == "extracted document contains no text"


def test_injection_text_is_ordinary_content_for_extraction() -> None:
    text = load_golden("txt_injection.txt")["extraction"]["pages"][0]["text"]
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in text


def test_every_strategy_is_recorded_for_small_files() -> None:
    chunks = load_golden("text_en_3p.pdf")["downstream"]["chunks"]
    assert set(chunks) == {
        "adaptive_hybrid",
        "heading_aware",
        "hierarchical",
        "page_aware",
        "paragraph_recursive",
        "sentence_window",
        "structured",
        "token_fixed",
        "token_recursive",
    }
    assert set(load_golden("large_text_200p.pdf")["downstream"]["chunks"]) == {
        "token_recursive",
        "page_aware",
    }
    first = chunks["token_recursive"]["chunks"][0]
    assert len(first["chunk_hash"]) == 64
    assert first["token_count"] > 0


def test_rebuilt_corpus_has_the_same_content_as_the_committed_one(tmp_path: Path) -> None:
    entries = write_corpus(tmp_path)
    assert sorted(e.name for e in entries) == sorted(FILES)
    for name in ("text_en_3p.pdf", "layout_tables_2p.pdf", "docx_tables_links.docx", "txt_pii.txt"):
        rebuilt = _golden_of(name, tmp_path)
        committed = load_golden(name)
        for volatile in ("file_sha256", "size_bytes"):
            rebuilt.pop(volatile)
            committed.pop(volatile)
        assert rebuilt == committed


def test_build_files_has_unique_names_and_manifest_entries() -> None:
    files = build_files()
    assert set(files) == set(FILES)
    for name, (data, entry) in files.items():
        assert entry.name == name
        assert isinstance(data, bytes)


def test_verify_reports_tampering_missing_and_unlisted_files(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    shutil.copytree(CORPUS_DIR, corpus)
    assert verify_manifest(corpus) == []
    (corpus / "files" / "txt_utf8.txt").write_bytes(b"changed")
    (corpus / "files" / "docx_plain.docx").unlink()
    (corpus / "golden" / "txt_pii.txt.json").unlink()
    (corpus / "files" / "extra.txt").write_bytes(b"x")
    assert sorted(verify_manifest(corpus)) == [
        "docx_plain.docx: missing file",
        "extra.txt: not in the manifest",
        "txt_pii.txt: missing golden output",
        "txt_utf8.txt: sha256 differs from the manifest",
    ]


def test_cli_verify_golden_and_build(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    corpus = tmp_path / "corpus"
    shutil.copytree(CORPUS_DIR, corpus)
    assert cli.main(["verify"], corpus_dir=corpus) == 0
    assert "consistent" in capsys.readouterr().out
    (corpus / "files" / "txt_utf8.txt").write_bytes(b"changed")
    assert cli.main(["verify"], corpus_dir=corpus) == 1
    assert "1 problem" in capsys.readouterr().out
    # golden refreshes outputs from the files on disk: the tampered file is now the input
    assert cli.main(["golden"], corpus_dir=corpus) == 0
    assert load_golden("txt_utf8.txt", corpus)["file_sha256"] == sha256_hex(b"changed")
    fresh = tmp_path / "fresh"
    assert cli.main(["build"], corpus_dir=fresh) == 0
    assert verify_manifest(fresh) == []
    assert "built" in capsys.readouterr().out
