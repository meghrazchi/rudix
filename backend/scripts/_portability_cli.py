"""Shared argparse and output helpers of the portability scripts (R17-09)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from app.application.portability.cli_support import PassphraseSource


def add_passphrase_arguments(parser: argparse.ArgumentParser) -> None:
    """Where the passphrase comes from. Never a value on the command line."""
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--passphrase-env", metavar="NAME", help="Environment variable holding it")
    group.add_argument("--passphrase-fd", type=int, metavar="FD", help="File descriptor to read")
    group.add_argument("--passphrase-file", type=Path, metavar="PATH", help="File holding it")


def passphrase_source(args: argparse.Namespace) -> PassphraseSource:
    return PassphraseSource(
        env_name=args.passphrase_env, fd=args.passphrase_fd, file=args.passphrase_file
    )


def add_organization(parser: argparse.ArgumentParser, *, help_text: str) -> None:
    parser.add_argument("--organization-id", type=UUID, required=True, help=help_text)


def emit(data: dict[str, Any]) -> None:
    """Print one JSON document (counts, ids, checksums; never content or the passphrase)."""
    sys.stdout.write(json.dumps(data, indent=2, sort_keys=True, default=str) + "\n")
