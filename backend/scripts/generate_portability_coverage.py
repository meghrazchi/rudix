#!/usr/bin/env python3
"""Write ``docs/api/PORTABILITY_COVERAGE.md`` from the portability registry (R17-01).

Usage:
    python scripts/generate_portability_coverage.py            # rewrite the file
    python scripts/generate_portability_coverage.py --check    # exit 1 if it is stale
    python scripts/generate_portability_coverage.py --out PATH
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
DEFAULT_OUT = BACKEND.parent / "docs" / "api" / "PORTABILITY_COVERAGE.md"


def main(argv: Sequence[str] | None = None) -> int:
    sys.path.insert(0, str(BACKEND))
    from app.domains.portability.registry.coverage_doc import (
        REGENERATE_HINT,
        render_coverage,
    )

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the file is stale")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    text = render_coverage()
    if args.check:
        current = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if current != text:
            print(f"{args.out} is stale. Regenerate it: {REGENERATE_HINT}", file=sys.stderr)
            return 1
        return 0
    args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
