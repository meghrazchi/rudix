"""Share of the facts of generated documents that survive extraction, cleaning, and chunking.

    python scripts/ingest_accuracy_benchmark.py                 # the sets used for tuning
    python scripts/ingest_accuracy_benchmark.py --set unseen    # never used for tuning
    python scripts/ingest_accuracy_benchmark.py --speed         # seconds per page, text PDFs

Runs offline and stores nothing. Table values count only in a chunk that also shows their
row and column header. The documents are generated: they prove that a layout works, not how
often customer documents have it.
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ingest_accuracy.checks import Case, score, write
from scripts.ingest_accuracy.office_cases import office_cases
from scripts.ingest_accuracy.pdf_cases import pdf_cases
from scripts.ingest_accuracy.runner import ingest
from scripts.ingest_accuracy.speed import measure_speed
from scripts.ingest_accuracy.unseen import unseen_office, unseen_pdf

SETS = {
    "tuned": lambda: [*pdf_cases(), *office_cases()],
    "unseen": lambda: [*unseen_pdf(), *unseen_office()],
}


def run(cases: Sequence[Case], *, show_failed: bool) -> None:
    passed: Counter[str] = Counter()
    total: Counter[str] = Counter()
    with tempfile.TemporaryDirectory() as folder:
        for case in cases:
            chunks, _seconds = ingest(write(case, Path(folder)), case.file_type, case.language)
            result = score(case, chunks)
            total.update(kind for kind, _what, _holds in case.checks)
            passed.update(kind for kind, _what, _holds in case.checks)
            passed.subtract(kind for kind, _what in result.failed)
            print(f"{case.name:24} {result.passed}/{len(case.checks)}", flush=True)
            for kind, what in result.failed if show_failed else ():
                print(f"    {kind}: {what[:90]}")
    for kind in sorted(total):
        print(f"{kind:10} {passed[kind]}/{total[kind]}")
    print(f"{'all':10} {passed.total()}/{total.total()}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--set", choices=SETS, default="tuned", dest="cases")
    parser.add_argument("--failed", action="store_true", help="name the failed checks")
    parser.add_argument("--speed", action="store_true", help="time text extraction instead")
    parser.add_argument("--repeats", type=int, default=5)
    args = parser.parse_args(argv)
    if args.speed:
        measure_speed(args.repeats)
    else:
        run(SETS[args.cases](), show_failed=args.failed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
