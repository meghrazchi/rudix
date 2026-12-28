"""Import an organization archive into a NEW organization (1.7.0, R17-09).

Operator tool, usable when the owner import API is off. The archive is uploaded as an import
job recorded under ``--organization-id`` (an existing organization that acts as the requester);
the imported organization is always new. Reports are the full operator view.

    python scripts/org_import.py validate --organization-id <uuid> --archive org.rxa
    python scripts/org_import.py apply --organization-id <uuid> --job-id <uuid> \
        [--mapping members.json] [--owner EMAIL] [--send-set-password-emails]
    python scripts/org_import.py resume --organization-id <uuid> --job-id <uuid>
    python scripts/org_import.py rollback --organization-id <uuid> --job-id <uuid>
    python scripts/org_import.py status --organization-id <uuid> --job-id <uuid>

``validate``, ``apply`` and ``resume`` read the archive passphrase from a hidden prompt, an
environment variable (``--passphrase-env NAME``), a file descriptor or a file; never argv.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

from _portability_cli import (
    add_organization,
    add_passphrase_arguments,
    emit,
    passphrase_source,
)

from app.application.portability import cli_ops
from app.application.portability.cli_support import CliError, read_passphrase


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import an organization archive.")
    commands = parser.add_subparsers(dest="command", required=True)

    validate = commands.add_parser("validate", help="Upload and validate an archive")
    add_organization(validate, help_text="The organization the import is recorded under")
    validate.add_argument("--archive", type=Path, required=True)
    add_passphrase_arguments(validate)

    apply = commands.add_parser("apply", help="Create the new organization from a validated job")
    resume = commands.add_parser("resume", help="Continue a failed or interrupted apply")
    for parser_ in (apply, resume):
        add_organization(parser_, help_text="The organization the import is recorded under")
        parser_.add_argument("--job-id", type=UUID, required=True)
        add_passphrase_arguments(parser_)
    apply.add_argument("--mapping", type=Path, help="JSON member mapping file")
    apply.add_argument("--send-set-password-emails", action="store_true")
    apply.add_argument(
        "--owner", metavar="EMAIL", help="Owner of the new organization (after mapping)"
    )

    for name, text in (("rollback", "Delete a failed import's organization"), ("status", "Show")):
        sub = commands.add_parser(name, help=text)
        add_organization(sub, help_text="The organization the import is recorded under")
        sub.add_argument("--job-id", type=UUID, required=True)
    return parser.parse_args(argv)


async def run(args: argparse.Namespace, *, env: cli_ops.CliEnv | None = None) -> dict[str, Any]:
    chosen = env or cli_ops.default_env()
    org: UUID = args.organization_id
    if args.command == "validate":
        passphrase = read_passphrase(passphrase_source(args))
        return await cli_ops.validate_archive(
            chosen, organization_id=org, archive=args.archive, passphrase=passphrase
        )
    if args.command in ("apply", "resume"):
        passphrase = read_passphrase(passphrase_source(args))
        return await cli_ops.apply_import(
            chosen,
            organization_id=org,
            job_id=args.job_id,
            passphrase=passphrase,
            mapping_file=getattr(args, "mapping", None),
            send_set_password_emails=getattr(args, "send_set_password_emails", False),
            owner_email=getattr(args, "owner", None),
            resume=args.command == "resume",
        )
    if args.command == "rollback":
        return await cli_ops.rollback_import(chosen, organization_id=org, job_id=args.job_id)
    return await cli_ops.import_status(chosen, org, args.job_id)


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
