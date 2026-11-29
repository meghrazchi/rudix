#!/usr/bin/env python3
"""Check the public API against the committed 1.0 contract (R10-01).

Compares the live public OpenAPI export (the same document as
``scripts/export_openapi.py --public``) with the baseline
``docs/api/contract/openapi.public.v1.json`` and fails when a change can break a client
written against the baseline. Additive changes (new paths, operations, optional
parameters and properties, response enum values, deprecations) are reported and pass.
The rules are in ``app/api/contract_compat.py``; docs/29 "The 1.0 contract" explains them.

No services are started; the export environment comes from ``export_openapi.py``.

Usage:
    python scripts/check_api_compat.py                       # live export vs baseline
    python scripts/check_api_compat.py --format json         # machine-readable findings
    python scripts/check_api_compat.py --baseline A --current B   # compare two files
    python scripts/check_api_compat.py --write-baseline      # release integrator only

``--write-baseline`` rewrites the baseline with the live export, and refuses (exit 1) when
the live export has a breaking finding against the existing baseline.

Exit codes: 0 no breaking finding, 1 breaking finding, 2 usage or I/O error.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
REPO = SCRIPTS.parents[1]
DEFAULT_BASELINE = REPO / "docs" / "api" / "contract" / "openapi.public.v1.json"
MAX_REPORT_LINES = 100
HINT = (
    'See docs/29_PUBLIC_API_AND_DEPRECATION_POLICY.md, "The 1.0 contract": only additive '
    "changes are allowed in /api/v1; a breaking change needs /api/v2."
)

EXIT_OK = 0
EXIT_BREAKING = 1
EXIT_USAGE = 2

SchemaLoader = Callable[[], dict[str, Any]]


def _export_module() -> ModuleType:
    """Load the sibling ``export_openapi.py`` (works whether or not scripts/ is on sys.path)."""
    spec = importlib.util.spec_from_file_location(
        "rudix_export_openapi", SCRIPTS / "export_openapi.py"
    )
    if spec is None or spec.loader is None:  # pragma: no cover - the file ships with the repo
        raise ImportError("scripts/export_openapi.py not found")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_live_public_schema() -> dict[str, Any]:
    """The live public document, built exactly as ``export_openapi.py --public`` builds it."""
    export = _export_module()
    export.prepare_environment()
    # Importing the app prints startup lines; keep stdout for the report (``--format json``).
    with contextlib.redirect_stdout(sys.stderr):
        schema: dict[str, Any] = export.load_public_schema()
    return schema


def serialize(schema: dict[str, Any]) -> str:
    """Same bytes as ``export_openapi.py`` writes, so the baseline diffs cleanly."""
    return json.dumps(schema, indent=2) + "\n"


class UsageError(Exception):
    """A missing or unreadable input; exit code 2."""


def _read(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise UsageError(f"{path} does not exist.") from exc
    except OSError as exc:
        raise UsageError(f"{path} cannot be read: {exc.strerror}.") from exc
    except json.JSONDecodeError as exc:
        raise UsageError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise UsageError(f"{path} is not an OpenAPI document (expected a JSON object).")
    return document


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--baseline",
        type=Path,
        default=DEFAULT_BASELINE,
        help="baseline document (default: docs/api/contract/openapi.public.v1.json)",
    )
    parser.add_argument(
        "--current",
        type=Path,
        help="compare this file instead of the live public export",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="rewrite the baseline with the live export when nothing breaks",
    )
    args = parser.parse_args(argv)
    if args.write_baseline and args.current is not None:
        parser.error("--write-baseline writes the live export; it cannot be used with --current")
    return args


def _report_text(findings: list[Any], baseline: Path) -> None:
    from app.api.contract_compat import BREAKING

    ordered = sorted(findings, key=lambda finding: finding.severity != BREAKING)
    broken = sum(1 for finding in findings if finding.severity == BREAKING)
    additive = len(findings) - broken
    if broken:
        print(f"API compatibility: {broken} breaking, {additive} additive change(s) vs {baseline}.")
    else:
        print(f"API compatibility: no breaking change vs {baseline} ({additive} additive).")
    for finding in ordered[:MAX_REPORT_LINES]:
        label = "BREAKING" if finding.severity == BREAKING else "additive"
        print(f"  {label} {finding.rule} {finding.pointer}: {finding.message}")
    if len(ordered) > MAX_REPORT_LINES:
        print(f"  ... and {len(ordered) - MAX_REPORT_LINES} more")
    if findings:
        print(HINT)


def _report_json(findings: list[Any], baseline: Path) -> None:
    from app.api.contract_compat import BREAKING

    payload = {
        "baseline": str(baseline),
        "breaking": sum(1 for finding in findings if finding.severity == BREAKING),
        "non_breaking": sum(1 for finding in findings if finding.severity != BREAKING),
        "findings": [finding.to_dict() for finding in findings],
    }
    print(json.dumps(payload, indent=2))


def main(argv: Sequence[str] | None = None, loader: SchemaLoader | None = None) -> int:
    try:
        args = _parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE

    from app.api.contract_compat import BREAKING, compare

    try:
        baseline = _read(args.baseline)
        if args.current is not None:
            current = _read(args.current)
        else:
            current = (loader or load_live_public_schema)()
    except UsageError as exc:
        print(f"API compatibility: {exc}", file=sys.stderr)
        return EXIT_USAGE

    findings = compare(baseline, current)
    if args.format == "json":
        _report_json(findings, args.baseline)
    else:
        _report_text(findings, args.baseline)
    has_breaking = any(finding.severity == BREAKING for finding in findings)

    if args.write_baseline:
        if has_breaking:
            print(
                "API compatibility: baseline NOT written; fix the breaking changes first.",
                file=sys.stderr,
            )
            return EXIT_BREAKING
        try:
            args.baseline.write_text(serialize(current), encoding="utf-8")
        except OSError as exc:
            print(f"API compatibility: cannot write {args.baseline}: {exc}", file=sys.stderr)
            return EXIT_USAGE
        print(f"API compatibility: baseline written to {args.baseline}", file=sys.stderr)
    return EXIT_BREAKING if has_breaking else EXIT_OK


if __name__ == "__main__":
    # Running as a script puts scripts/ (not backend/) on sys.path.
    sys.path.insert(0, str(SCRIPTS.parent))
    sys.exit(main())
