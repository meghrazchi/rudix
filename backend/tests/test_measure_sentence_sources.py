"""The offline measure: right numbers per behaviour, on examples nothing was tuned on."""

from __future__ import annotations

import pytest

from scripts.measure_sentence_sources import MODES, Score, load, main, score


@pytest.mark.parametrize(
    ("mode", "recall", "precision"),
    [
        ("obeys", 1.0, 1.0),
        ("plain", 1.0, 1.0),
        ("ignores", 0.3, 1.0),
        ("claims", 0.5, 1.0),
        ("errs", 0.75, 0.85),
    ],
)
def test_held_out_examples(mode: str, recall: float, precision: float) -> None:
    total = sum((score(case, mode) for case in load("held_out")), Score())
    assert total.supported == 55
    assert total.recall >= recall
    assert total.precision >= precision


def test_report() -> None:
    lines: list[str] = []
    main("dev", lines.append)
    assert len(lines) == len(MODES)
    assert Score().recall == 0.0 and Score().precision == 1.0
