#!/usr/bin/env python3
"""Write or check the generated route index ``docs/api/ROUTE_INDEX.md`` (1.0.0, R10-01).

Usage:
    python scripts/export_route_index.py                # write docs/api/ROUTE_INDEX.md
    python scripts/export_route_index.py --check        # exit 1 if the committed file differs
    python scripts/export_route_index.py --output PATH  # another target (tests)

The app is imported with the same environment as ``export_openapi.py`` (no services are
started). The rows come from ``app/api/route_index.py``.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
DEFAULT_OUTPUT = REPO / "docs" / "api" / "ROUTE_INDEX.md"
REGENERATE_HINT = "Regenerate it: cd backend && .venv/bin/python scripts/export_route_index.py"

IndexLoader = Callable[[], str]


def _export_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "rudix_export_openapi_for_route_index", SCRIPTS / "export_openapi.py"
    )
    if spec is None or spec.loader is None:  # pragma: no cover - the file ships with the repo
        raise ImportError("scripts/export_openapi.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_index() -> str:
    """Render the index from the live app, imported with the export environment."""
    export = _export_module()
    export.prepare_environment()
    if str(SCRIPTS.parent) not in sys.path:  # pragma: no cover - set when run from backend/
        sys.path.insert(0, str(SCRIPTS.parent))
    # Importing the app prints startup lines; keep stdout for the result.
    with contextlib.redirect_stdout(sys.stderr):
        from app.api.route_index import build_rows, render
        from app.main import app

        api_prefix = str(export._FORCED["API_PREFIX"])
        return render(build_rows(app.routes, api_prefix=api_prefix))


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Write or check docs/api/ROUTE_INDEX.md.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--check", action="store_true", help="exit 1 when the committed index differs"
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, loader: IndexLoader = load_index) -> int:
    args = _parse_args(argv)
    rendered = loader()
    target: Path = args.output
    if args.check:
        current = target.read_text(encoding="utf-8") if target.exists() else None
        if current == rendered:
            print(f"{target} is up to date.")
            return 0
        print(f"{target} differs from the app's routes.", file=sys.stderr)
        print(REGENERATE_HINT, file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(rendered, encoding="utf-8")
    print(f"Route index written to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
