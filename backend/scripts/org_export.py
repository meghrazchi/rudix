"""Export one organization to an encrypted archive file (1.7.0, R17-09).

Operator tool: it works when the owner API is off and for instances that cannot reach each
other. Runs the same export as the API job, in this process, then copies the archive from
private storage to a new file (mode 0600). The passphrase comes from a hidden prompt, an
environment variable (``--passphrase-env NAME``), a file descriptor or a file; never argv.

Usage (inside the API container, with the production environment):
    python scripts/org_export.py --organization-id <uuid> --output /secure/org.rxa
    python scripts/org_export.py --organization-id <uuid> --output org.rxa \
        --passphrase-env ARCHIVE_PASSPHRASE --strict --no-vectors
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from _portability_cli import (
    add_organization,
    add_passphrase_arguments,
    emit,
    passphrase_source,
)

from app.application.portability import cli_ops
from app.application.portability.cli_support import CliError, read_passphrase
from app.domains.portability.services.export.options import ExportOptions

DATE_SCOPES = ("chat", "usage", "audit")


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Export an organization to an encrypted archive.")
    add_organization(parser, help_text="The organization to export")
    parser.add_argument("--output", type=Path, required=True, help="New archive file")
    add_passphrase_arguments(parser)
    parser.add_argument("--strict", action="store_true", help="Fail when a file or vector is lost")
    parser.add_argument("--freeze", action="store_true", help="Make the organization read-only")
    parser.add_argument("--no-objects", action="store_true", help="Leave out stored files")
    parser.add_argument("--no-vectors", action="store_true", help="Leave out vectors")
    parser.add_argument("--no-graph", action="store_true", help="Leave out the graph")
    parser.add_argument("--exclude-evaluation-results", action="store_true")
    parser.add_argument("--date-from", type=datetime.fromisoformat, help="History from (ISO)")
    parser.add_argument("--date-to", type=datetime.fromisoformat, help="History to (ISO)")
    parser.add_argument(
        "--date-scope", action="append", choices=DATE_SCOPES, help="History group (repeatable)"
    )
    return parser.parse_args(argv)


def options_from_args(args: argparse.Namespace) -> ExportOptions:
    return ExportOptions(
        strict=args.strict,
        freeze=args.freeze,
        include_objects=not args.no_objects,
        include_vectors=not args.no_vectors,
        include_graph=not args.no_graph,
        exclude_evaluation_results=args.exclude_evaluation_results,
        date_from=args.date_from,
        date_to=args.date_to,
        date_scopes=frozenset(args.date_scope or DATE_SCOPES),
    )


async def run(args: argparse.Namespace, *, env: cli_ops.CliEnv | None = None) -> dict[str, Any]:
    passphrase = read_passphrase(passphrase_source(args), confirm=True)
    return await cli_ops.export_organization(
        env or cli_ops.default_env(),
        organization_id=args.organization_id,
        output=args.output,
        options=options_from_args(args),
        passphrase=passphrase,
    )


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Callable[[argparse.Namespace], Any] = run,
) -> int:
    args = parse_args(argv)
    try:
        emit(asyncio.run(runner(args)))
    except CliError as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
