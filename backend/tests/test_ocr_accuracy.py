"""The OCR benchmark: its measures, and minimum accuracy on a few generated pages."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from app.domains.documents.ocr.tesseract_cli import installed_languages
from scripts import ocr_accuracy_benchmark
from scripts.ocr_benchmark.metrics import cell_f1, cer, label_recall, wer

needs_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None or not {"eng", "osd"} <= installed_languages(),
    reason="the Tesseract program is not installed",
)


def _run(tmp_path: Path, *arguments: str) -> dict[str, dict[str, float]]:
    target = tmp_path / "result.json"
    assert ocr_accuracy_benchmark.main([*arguments, "--json", str(target)]) == 0
    result: dict[str, dict[str, float]] = json.loads(target.read_text())
    return result


def test_measures() -> None:
    assert cer("abcd", "abcd") == 0 and cer("abcd", "abxd") == 0.25
    assert wer("one two", "one too") == 0.5
    table = [["a", "b"], ["1", "2"]]
    assert cell_f1([table], [table]) == 1.0 and cell_f1([table], []) == 0.0
    # A right value in the wrong column does not count.
    assert cell_f1([table], [[["a", "b"], ["2", "1"]]]) == 0.5
    assert label_recall(["North", "42"], "42 South") == 0.5


def test_text_layers_need_no_ocr_engine(tmp_path: Path) -> None:
    names = ["native_ruled", "native_borderless", "native_merged_header", "native_two_pages",
             "native_vector_chart"]  # fmt: skip
    result = _run(tmp_path, *(part for name in names for part in ("--case", name)))
    assert sorted(result) == sorted(names)
    for name, values in result.items():
        assert values.get("f1", values.get("recall")) == 1.0, name


@needs_tesseract
def test_scans_stay_accurate(tmp_path: Path) -> None:
    cases = ["skewed_3deg", "rotated_90", "two_columns", "scan_borderless", "scan_chart"]
    result = _run(tmp_path, *(part for name in cases for part in ("--case", name)))
    for name in cases[:3]:
        assert result[name]["wer"] <= 0.02, name
    assert result["scan_borderless"]["f1"] >= 0.95
    assert result["scan_chart"]["recall"] >= 0.9
