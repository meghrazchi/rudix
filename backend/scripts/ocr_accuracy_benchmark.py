"""Accuracy and speed of text extraction and OCR on generated pages with known truth.

    python scripts/ocr_accuracy_benchmark.py                  # the engine of the settings
    OCR_RECOGNIZER=pymupdf python scripts/ocr_accuracy_benchmark.py

Runs offline: pages are generated, and nothing is sent anywhere. Needs the Tesseract program
with eng, deu, fra, spa, ara, and fas. Times describe the machine they were taken on; the
pages are cleaner than real scans, so the error rates are a lower bound.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ocr_benchmark.corpus import build, cases
from scripts.ocr_benchmark.final_check import final_check
from scripts.ocr_benchmark.held_out import held_out
from scripts.ocr_benchmark.runner import measure


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else "")
    sets = {"main": cases, "held-out": held_out, "final-check": final_check}
    parser.add_argument("--set", choices=sets, default="main", dest="pages")
    parser.add_argument("--case", action="append", help="only these cases")
    parser.add_argument("--json", type=Path, help="also write the results to this file")
    args = parser.parse_args(argv)
    chosen = sets[args.pages]()
    if args.case:
        chosen = [item for item in chosen if item[0].name in args.case]
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        for case, path in build(Path(folder), chosen):
            results[case.name] = measure(case, path)
            values = " ".join(f"{key} {value:.3f}" for key, value in results[case.name].items())
            print(f"{case.name:22} {values}", flush=True)
    peak = [
        resource.getrusage(w).ru_maxrss for w in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    ]
    unit = 1024 * 1024 if sys.platform == "darwin" else 1024
    print(f"peak memory: process {peak[0] / unit:.0f} MB, largest child {peak[1] / unit:.0f} MB")
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
