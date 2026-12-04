"""Build or verify the document-processing corpus and its golden outputs (1.5.0, R15-01).

    python scripts/build_docproc_corpus.py build    # regenerate files, manifest, golden
    python scripts/build_docproc_corpus.py golden   # recompute golden outputs only
    python scripts/build_docproc_corpus.py verify   # check files against the manifest

Regenerating changes the committed PDF and DOCX bytes (library timestamps and ids), so a
rebuild is a reviewed change. ``golden`` keeps the files and refreshes the outputs, which is
what a deliberate change of the Python implementation needs. Scanned files run OCR at the
configured dpi, so ``golden`` needs Tesseract with the eng, deu, spa, and fra language data.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.docproc_corpus.builder import CorpusEntry
from scripts.docproc_corpus.manifest import (
    CORPUS_DIR,
    build_all,
    load_manifest,
    refresh_golden,
    verify_manifest,
)


def _entries_from_manifest(corpus_dir: Path) -> list[CorpusEntry]:
    return [
        CorpusEntry(
            name=record["name"],
            file_type=record["file_type"],
            tags=tuple(record["tags"]),
            language=record["language"],
            ocr_languages=record["ocr_languages"],
            notes=record["notes"],
        )
        for record in load_manifest(corpus_dir)["files"]
    ]


def main(argv: Sequence[str] | None = None, *, corpus_dir: Path = CORPUS_DIR) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument("command", choices=["build", "golden", "verify"])
    args = parser.parse_args(argv)
    if args.command == "build":
        entries = build_all(corpus_dir)
        print(f"built {len(entries)} files in {corpus_dir}")
        return 0
    if args.command == "golden":
        refresh_golden(_entries_from_manifest(corpus_dir), corpus_dir)
        print("golden outputs refreshed")
        return 0
    problems = verify_manifest(corpus_dir)
    for problem in problems:
        print(problem)
    print("corpus is consistent" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
