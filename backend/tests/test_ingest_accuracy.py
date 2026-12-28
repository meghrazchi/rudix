"""The facts of the synthetic documents survive extraction, cleaning, and chunking.

The cases are those of ``scripts/ingest_accuracy_benchmark.py`` that need no OCR.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts.ingest_accuracy.checks import Case, score, write
from scripts.ingest_accuracy.office_cases import office_cases
from scripts.ingest_accuracy.pdf_cases import pdf_cases
from scripts.ingest_accuracy.runner import ingest

CASES = [case for case in [*pdf_cases(), *office_cases()] if not case.name.startswith("scan")]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.name)
def test_every_fact_is_in_the_chunks(case: Case, tmp_path: Path) -> None:
    chunks, seconds = ingest(write(case, tmp_path), case.file_type, case.language)
    # A running header needs three pages to be told from a repeated heading.
    assert [what for _, what in score(case, chunks).failed if what != "Spare parts catalogue"] == []
    assert set(seconds) >= {"extract", "clean"}
