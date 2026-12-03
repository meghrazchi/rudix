"""Expected outputs of the Python text stages for docproc's parity tests (1.5.0, R15-06).

``/v1/normalize-scan`` and ``/v1/chunk`` must reproduce the Python cleaning, language
detection, DLP counts, and chunking exactly. This module computes the Python outputs for a
fixed set of inputs: hand-written edge cases (control characters, every Python line and
space boundary, Markdown blocks, PII next to each lookahead, multi-byte characters a token
window cuts) and the small files of the R15-01 corpus (their extracted pages from the golden
outputs, OCR text merged as the pipeline merges it). The committed result
(``services/docproc/crates/text/tests/fixtures/python_parity.json``) is what the Rust
crate's ``python_parity`` test compares against; ``tests/test_docproc_text_patterns_r15_06.py``
recomputes it, so a change of the Python implementation without the Rust one fails CI.

Chunk text is stored as SHA-256 only. ``chunk_hash`` is the worker's own function of the
text, so equal text means an equal ``chunk_hash``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

from scripts.docproc_corpus.dlp_patterns import REPO_ROOT
from scripts.docproc_corpus.manifest import load_golden, load_manifest

FIXTURE_PATH = (
    REPO_ROOT
    / "services"
    / "docproc"
    / "crates"
    / "text"
    / "tests"
    / "fixtures"
    / "python_parity.json"
)
GENERATOR = "backend/scripts/docproc_text_parity.py fixtures"
STRATEGIES = (
    "token_recursive",
    "token_fixed",
    "paragraph_recursive",
    "sentence_window",
    "page_aware",
    "heading_aware",
)
# (chunk size, overlap, embedding model): the corpus parameters, small windows that cut
# characters and sentences, and the o200k encoding.
CHUNK_CONFIGS: tuple[tuple[int, int, str], ...] = (
    (700, 120, "text-embedding-3-small"),
    (40, 8, "text-embedding-3-small"),
    (12, 3, "gpt-4o"),
)
# Corpus files: the corpus parameters and the small windows (enough to cross every page).
CORPUS_CHUNK_CONFIGS = CHUNK_CONFIGS[:2]
MIN_CHARS_PER_PAGE = 30
_DOCUMENT_ID = UUID(int=1)

EDGE_CASES: tuple[tuple[str, list[tuple[int, str]]], ...] = (
    (
        "controls_and_whitespace",
        [
            (1, "  Title\x00 line\t\twith\x0b\x0ctabs \r\n\r\n\r\n\r\nnext\x07\x85 para \xa0　\n"),
            (2, "a\rb\r\nc\x1c\x1d\x1e\x1fd e f​g"),
            (3, "\n\n\n"),
            (4, "line one\n  \n\t\nline two\n\n\n\nline three   "),
        ],
    ),
    (
        "markdown_blocks",
        [
            (
                1,
                "# Policy Handbook #\n\nIntro paragraph line one\nline two\n\n"
                "LEAVE AND TIME OFF\n- first item\n- second item\n  continued item\n"
                "* star item\n+ plus item\n• bullet item\nafter list\n\n"
                "| Name | Days |\n|------|------|\n| Annual | 25 |\n|x|\nplain after\n"
                "```python\ndef f():\n    return 1\n```\nUnderlined\n==========\n"
                "Second level\n------\n1. one\n2) two\n3: three\n4 four\n"
                "~~~\nunterminated fence\n",
            ),
            (
                2,
                "## Sick Leave\nShort.\n### Details\nText under details.\n"
                "#NoSpaceHeading\n####### seven hashes\nA | B\nC\n\n   indented para",
            ),
            (3, "| open table\n| row two |"),
        ],
    ),
    (
        "sentences",
        [
            (
                1,
                "First sentence. Second one! Third? Fourth… Fifth.  'Quoted' start. "
                '"Double" start. 7 starts with digit. lowercase does not split. '
                "Mr. Smith went. e.g. this. End.　Ideographic space. End.٣ Arabic digit.",
            ),
            (2, "One sentence only without terminal punctuation"),
            (
                3,
                " ".join(f"Sentence number {n} is here." for n in range(1, 40)),
            ),
        ],
    ),
    (
        "pii",
        [
            (
                1,
                "SSN 123-45-6789 and 123 45 6789; rejected 000-12-3456 666-12-3456 "
                "912-12-3456 123-00-4567 123-45-0000 a123-45-6789 1123-45-6789.\n"
                "Cards 4111 1111 1111 1111, 5500-0000-0000-0004, 6011000000000004, "
                "378282246310005, 341111111111111.\n"
                "Mail jane.doe@corp.io, ops+tag@mail.example.net, a@example.com, "
                "B@TEST.COM, c@sub.example.org, x@localhost, y@host.localhost.\n"
                "Phones 555-123-4567, (555) 123-4567, +1 555.123.4567, 1-555-123-4567, "
                "555 123 4567.\n"
                "IBAN DE89370400440532013000, GB82WEST12345698765432, "
                "xDE89370400440532013000, DE8937040044053201300012345678901234.",
            ),
            (2, "Ünïcödé 123-45-6789 é4111111111111111 ٣٣٣-12-3456"),
        ],
    ),
    (
        "languages",
        [
            (1, "Die Größe der Übung ist schön und gut, danke für alles."),
            (2, "¿Dónde está el niño? Mañana vamos al mercado otra vez."),
            (3, "Le café est très élégant à côté de la gare du nord."),
        ],
    ),
    (
        "multibyte_and_unordered",
        [
            (3, "日本語のテキストです。🦀 Rust 🦀 and émojis 👩‍👩‍👧 Ω≈ç√∫ " * 6),
            (1, "Ελληνικά κείμενα και русский текст. " * 5),
            (2, "<|endoftext|> special token text stays ordinary. " * 4),
            (2, "Duplicate page number keeps input order."),
        ],
    ),
)


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sections(pages: list[tuple[int, str]]) -> list[Any]:
    from app.domains.documents.services.text_extraction import ExtractedSection

    return [ExtractedSection(page_number=n, text=t, char_count=len(t)) for n, t in pages]


def _corpus_pages(name: str) -> list[tuple[int, str]] | None:
    """The pages the clean stage would read for a small corpus file (OCR merged)."""
    from app.domains.documents.services.ocr_service import (
        OcrDocumentResult,
        OcrPageResult,
        merge_ocr_with_sections,
    )

    golden = load_golden(name)
    pages = golden.get("extraction", {}).get("pages")
    if not pages or "downstream" not in golden or any("text" not in p for p in pages):
        return None
    native = _sections([(p["page_number"], p["text"]) for p in pages])
    ocr = golden.get("ocr")
    if ocr is not None:
        result = OcrDocumentResult(
            status=ocr["status"],
            pages=[
                OcrPageResult(
                    page_number=p["page_number"], text=p["text"], languages=[], status=p["status"]
                )
                for p in ocr["pages"]
            ],
            duration_ms=0,
            languages=[],
        )
        native = merge_ocr_with_sections(native, result, min_chars_per_page=MIN_CHARS_PER_PAGE)
    return [(s.page_number, s.text) for s in native]


def corpus_cases() -> list[tuple[str, list[tuple[int, str]]]]:
    cases = []
    for record in load_manifest()["files"]:
        pages = _corpus_pages(record["name"])
        if pages:
            cases.append((f"corpus:{record['name']}", pages))
    return cases


def clean_expected(pages: list[tuple[int, str]]) -> tuple[dict[str, Any], list[Any]]:
    """Cleaned pages, statistics, language, and DLP counts, as the stages compute them."""
    from dataclasses import asdict

    from app.domains.documents.services.dlp_service import scan_text_for_dlp
    from app.domains.documents.services.language_detection_service import (
        detect_language_from_text,
    )
    from app.domains.documents.services.text_normalization import clean_extracted_sections

    cleaned, stats = clean_extracted_sections(_sections(pages))
    joined = "\n".join(s.text for s in cleaned if s.text)
    language = detect_language_from_text(joined)
    dlp = scan_text_for_dlp(joined, enabled=True, action="warn", min_findings=1)
    record = {
        "pages": [
            {
                "page_number": s.page_number,
                "char_count": s.char_count,
                "text_sha256": sha256_hex(s.text),
            }
            for s in cleaned
        ],
        "stats": asdict(stats),
        "language": {"code": language.language_code, "confidence": language.confidence},
        "dlp": {
            "findings": [{"category": f.category, "count": f.count} for f in dlp.findings],
            "total_findings": dlp.total_findings,
            "skipped": dlp.skipped,
        },
    }
    return record, cleaned


def chunk_expected(strategy: str, size: int, overlap: int, model: str, pages: list[Any]) -> dict:
    """The chunks ``ChunkingService`` (as the chunk stage builds it) produces."""
    from app.domains.documents.chunking.strategies._base import resolve_encoding
    from app.domains.documents.services.chunking_service import ChunkingService

    service = ChunkingService(
        strategy=strategy,
        chunk_size_tokens=size,
        chunk_overlap_tokens=overlap,
        embedding_model=model,
        index_version="parity",
    )
    chunks = asyncio.run(service.chunk(document_id=_DOCUMENT_ID, pages=pages))
    return {
        "strategy": strategy,
        "chunk_size_tokens": size,
        "chunk_overlap_tokens": overlap,
        "min_tokens": service._profile.min_tokens,
        "encoding": resolve_encoding(model).name,
        "chunks": [
            {
                "chunk_index": c.chunk_index,
                "page_number": c.page_number,
                "token_count": c.token_count,
                "text_sha256": sha256_hex(c.text),
                "section_path": c.section_path,
                "block_type": c.block_type,
            }
            for c in chunks
        ],
    }


def case_expected(name: str, pages: list[tuple[int, str]], *, chunk_raw: bool) -> dict[str, Any]:
    """One fixture case. Corpus cases chunk the cleaned pages (as the pipeline does); edge
    cases chunk the raw pages too, so the strategies see every boundary character."""
    clean, cleaned = clean_expected(pages)
    chunk_input = _sections(pages) if chunk_raw else cleaned
    configs = CHUNK_CONFIGS if chunk_raw else CORPUS_CHUNK_CONFIGS
    return {
        "name": name,
        "pages": [{"page_number": n, "text": t} for n, t in pages],
        "chunk_input": "raw" if chunk_raw else "cleaned",
        "clean": clean,
        "chunks": [
            chunk_expected(strategy, size, overlap, model, chunk_input)
            for strategy in STRATEGIES
            for size, overlap, model in configs
        ],
    }


def generate() -> dict[str, Any]:
    cases = [case_expected(name, pages, chunk_raw=True) for name, pages in EDGE_CASES]
    cases += [case_expected(name, pages, chunk_raw=False) for name, pages in corpus_cases()]
    return {"generator": GENERATOR, "version": 1, "cases": cases}


def render() -> str:
    """Compact JSON, one case per line (reviewable diffs, small file)."""
    payload = generate()
    lines = [
        json.dumps(case, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        for case in payload["cases"]
    ]
    head = json.dumps(
        {key: value for key, value in payload.items() if key != "cases"}, sort_keys=True
    )
    return head[:-1] + ', "cases": [\n' + ",\n".join(lines) + "\n]}\n"


def write(path: Path = FIXTURE_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(), encoding="utf-8")
    return path
