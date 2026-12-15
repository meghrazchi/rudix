"""Operator CLI helpers for the portability scripts: passphrase input and safe output (R17-09).

The passphrase never comes from argv (it would show in the process list and shell history):
an environment variable name, a file descriptor, a file, or a hidden prompt.
"""

from __future__ import annotations

import getpass
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

MAX_PASSPHRASE_BYTES: Final[int] = 4096


class CliError(Exception):
    """A refusal with a message that is safe to print."""


@dataclass(frozen=True, slots=True)
class PassphraseSource:
    env_name: str | None = None
    fd: int | None = None
    file: Path | None = None


def _clean(raw: bytes | str) -> str:
    text = raw.decode("utf-8", errors="strict") if isinstance(raw, bytes) else raw
    return text.rstrip("\r\n")


def _read_fd(fd: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        part = os.read(fd, 1024)
        if not part:
            return b"".join(chunks)
        total += len(part)
        if total > MAX_PASSPHRASE_BYTES:
            raise CliError("The passphrase input is too long.")
        chunks.append(part)


def read_passphrase(
    source: PassphraseSource,
    *,
    confirm: bool = False,
    environ: Mapping[str, str] | None = None,
    prompt: Callable[[str], str] = getpass.getpass,
) -> str:
    """The passphrase from the one configured source, else a hidden prompt (twice to confirm)."""
    env = os.environ if environ is None else environ
    try:
        if source.env_name is not None:
            value = env.get(source.env_name)
            if value is None:
                raise CliError(f"The environment variable {source.env_name} is not set.")
            text = _clean(value)
        elif source.fd is not None:
            text = _clean(_read_fd(source.fd))
        elif source.file is not None:
            if source.file.stat().st_size > MAX_PASSPHRASE_BYTES:
                raise CliError("The passphrase input is too long.")
            text = _clean(source.file.read_bytes())
        else:
            text = prompt("Archive passphrase: ")
            if confirm and prompt("Repeat the passphrase: ") != text:
                raise CliError("The two passphrases differ.")
    except (OSError, UnicodeDecodeError) as exc:
        raise CliError("The passphrase could not be read.") from exc
    if not text:
        raise CliError("The passphrase is empty.")
    return text
