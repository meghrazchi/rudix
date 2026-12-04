"""Generate or check docproc's text parity inputs, and time the Python text stages (R15-06).

    python scripts/docproc_text_parity.py patterns  # regenerate crates/text/src/dlp_patterns.json
    python scripts/docproc_text_parity.py fixtures  # regenerate tests/fixtures/python_parity.json
    python scripts/docproc_text_parity.py check     # both files match the Python code (exit 1 if not)
    python scripts/docproc_text_parity.py bench     # Python CPU time on the fixture's corpus cases

``bench`` runs what ``/v1/normalize-scan`` and ``/v1/chunk`` replace (cleaning, language
detection, and DLP over the joined text; each ported strategy at the corpus parameters over
the cleaned pages) on the corpus cases of the parity fixture, and prints the median of
``--repeat`` runs. ``cargo run --release -p docproc-text --example text_bench`` times the Rust
crate on the same inputs. The numbers are local CPU measurements, not a production figure.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.docproc_corpus import dlp_patterns, text_parity


def corpus_inputs(path: Path = text_parity.FIXTURE_PATH) -> list[list[tuple[int, str]]]:
    """The pages of the fixture's corpus cases."""
    cases = json.loads(path.read_text(encoding="utf-8"))["cases"]
    return [
        [(page["page_number"], page["text"]) for page in case["pages"]]
        for case in cases
        if case["name"].startswith("corpus:")
    ]


async def _chunk_all(services: list[Any], pages: list[Any]) -> tuple[float, int]:
    """Seconds spent in the strategies (one event loop, so loop setup is not timed) and the
    number of chunks they produced."""
    seconds = 0.0
    count = 0
    for service in services:
        started = time.perf_counter()
        chunks = await service.chunk(document_id=text_parity._DOCUMENT_ID, pages=pages)
        seconds += time.perf_counter() - started
        count += len(chunks)
    return seconds, count


def _bench_once(inputs: list[list[tuple[int, str]]]) -> tuple[float, float, int]:
    from app.domains.documents.services.chunking_service import ChunkingService
    from app.domains.documents.services.dlp_service import scan_text_for_dlp
    from app.domains.documents.services.language_detection_service import (
        detect_language_from_text,
    )
    from app.domains.documents.services.text_normalization import clean_extracted_sections

    size, overlap, model = text_parity.CORPUS_CHUNK_CONFIGS[0]
    services = [
        ChunkingService(
            strategy=strategy,
            chunk_size_tokens=size,
            chunk_overlap_tokens=overlap,
            embedding_model=model,
            index_version="bench",
        )
        for strategy in text_parity.STRATEGIES
    ]
    clean_seconds = 0.0
    cleaned_inputs = []
    for pages in inputs:
        started = time.perf_counter()
        cleaned, _stats = clean_extracted_sections(text_parity._sections(pages))
        joined = "\n".join(s.text for s in cleaned if s.text)
        detect_language_from_text(joined)
        scan_text_for_dlp(joined, enabled=True, action="warn", min_findings=1)
        clean_seconds += time.perf_counter() - started
        cleaned_inputs.append(cleaned)

    async def chunk_inputs() -> list[tuple[float, int]]:
        return [await _chunk_all(services, cleaned) for cleaned in cleaned_inputs]

    timed = asyncio.run(chunk_inputs())
    chunk_seconds = sum(seconds for seconds, _count in timed)
    return clean_seconds * 1000, chunk_seconds * 1000, sum(count for _s, count in timed)


def bench(repeat: int, path: Path = text_parity.FIXTURE_PATH) -> dict[str, Any]:
    inputs = corpus_inputs(path)
    _clean, _chunk, chunks = _bench_once(inputs)  # warm-up: tokenizer and regex caches
    runs = [_bench_once(inputs) for _ in range(repeat)]
    return {
        "engine": "python",
        "cases": len(inputs),
        "chars": sum(len(text) for pages in inputs for _n, text in pages),
        "chunks": chunks,
        "repeat": repeat,
        "normalize_scan_ms": round(statistics.median(r[0] for r in runs), 2),
        "chunk_six_strategies_ms": round(statistics.median(r[1] for r in runs), 2),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("command", choices=["patterns", "fixtures", "check", "bench"])
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args(argv)
    if args.command == "patterns":
        print(f"wrote {dlp_patterns.write()}")
        return 0
    if args.command == "fixtures":
        print(f"wrote {text_parity.write()}")
        return 0
    if args.command == "bench":
        print(json.dumps(bench(max(1, args.repeat)), indent=2))
        return 0
    stale = []
    if not dlp_patterns.is_current():
        stale.append(str(dlp_patterns.PATTERNS_PATH))
    if text_parity.FIXTURE_PATH.read_text(encoding="utf-8") != text_parity.render():
        stale.append(str(text_parity.FIXTURE_PATH))
    for path in stale:
        print(f"stale: {path}")
    return 1 if stale else 0


if __name__ == "__main__":
    raise SystemExit(main())
