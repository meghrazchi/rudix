"""Tesseract through its command line program, with word boxes and word confidence.

The program runs once per page image with one thread (pages are parallel, see
``page_workers``); its memory is returned to the system after every page. PyMuPDF's built-in
Tesseract, the fallback, reports no confidence and reads a page as one block of text.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from app.domains.documents.ocr.page_image import Box, Gray

_PROGRAM = "tesseract"
_PREFIX = "rudix-ingest-"  # app.workers.ingestion.temp_files.PREFIX
_LANGUAGE = re.compile(r"[A-Za-z0-9_/]+")
_COLUMNS = 12
_WORD_LEVEL = "5"
AUTO = 3
SINGLE_BLOCK = 6
RAW_LINE = 13


@dataclass(frozen=True)
class Word:
    text: str
    box: Box  # image pixels
    confidence: float  # 0..1
    line: tuple[int, ...] = ()  # the engine's block, paragraph, and line


class TesseractError(RuntimeError):
    """The program failed; the message carries no page content."""


def _environment() -> dict[str, str]:
    """Only what the program needs: worker secrets stay in the worker."""
    kept = {name: os.environ[name] for name in ("PATH", "TESSDATA_PREFIX") if name in os.environ}
    return {**kept, "OMP_THREAD_LIMIT": "1", "LC_ALL": "C.UTF-8"}


def _run(arguments: list[str], *, timeout: float | None = None) -> str:
    try:
        done = subprocess.run(
            [shutil.which(_PROGRAM) or _PROGRAM, *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=_environment(),
            timeout=timeout or None,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise TesseractError("tesseract timed out") from None
    except OSError as exc:
        raise TesseractError(f"tesseract did not start: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise TesseractError(f"tesseract ended with status {done.returncode}")
    return done.stdout.decode("utf-8", errors="replace")


@lru_cache(maxsize=1)
def installed_languages() -> frozenset[str]:
    """Language data of the program; empty when it is not installed."""
    if shutil.which(_PROGRAM) is None:
        return frozenset()
    try:
        lines = _run(["--list-langs"], timeout=20).splitlines()[1:]
    except TesseractError:
        return frozenset()
    return frozenset(line.strip() for line in lines if line.strip())


@contextmanager
def _image_file(pixels: Gray, folder: str | None) -> Iterator[str]:
    """The image as a private file, removed at once. The program reads a pipe byte by byte,
    which costs more time than the recognition. The name prefix is that of the source copies,
    so the file of a killed process is swept with them (``temp_files``)."""
    height, width = pixels.shape
    with tempfile.NamedTemporaryFile(prefix=_PREFIX, suffix=".pgm", dir=folder) as handle:
        handle.write(b"P5 %d %d 255\n" % (width, height))
        handle.write(np.ascontiguousarray(pixels).tobytes())
        handle.flush()
        yield handle.name


def recognize(
    pixels: Gray, *, languages: list[str], dpi: float, mode: int = AUTO,
    timeout: float | None = None,
    folder: str | None = None,
) -> list[Word]:  # fmt: skip
    """The words of an image in Tesseract's reading order."""
    if not languages or any(not _LANGUAGE.fullmatch(code) for code in languages):
        raise TesseractError("invalid language code")
    with _image_file(pixels, folder) as name:
        arguments = [name, "-", "-l", "+".join(languages), "--psm", str(mode)]
        output = _run([*arguments, "--dpi", str(round(dpi)), "tsv"], timeout=timeout)
    words: list[Word] = []
    for line in output.splitlines()[1:]:
        cells = line.split("\t")
        if len(cells) != _COLUMNS or cells[0] != _WORD_LEVEL or not cells[11].strip():
            continue
        x, y, width, height = (float(value) for value in cells[6:10])
        words.append(
            Word(
                text=cells[11].strip(),
                box=(x, y, x + width, y + height),
                confidence=max(0.0, float(cells[10]) / 100),
                line=tuple(int(value) for value in cells[2:5]),
            )
        )
    return words


@dataclass(frozen=True)
class Orientation:
    rotate: int  # degrees clockwise that make the page upright
    script: str


def detect_orientation(
    pixels: Gray, *, dpi: float, timeout: float | None = None, folder: str | None = None
) -> Orientation | None:
    """Tesseract's orientation and script detection; None when the page has too little text."""
    try:
        with _image_file(pixels, folder) as name:
            output = _run([name, "-", "--psm", "0", "--dpi", str(round(dpi))], timeout=timeout)
    except TesseractError:
        return None
    rotate = re.search(r"^Rotate: (\d+)", output, re.MULTILINE)
    script = re.search(r"^Script: (\w+)", output, re.MULTILINE)
    if rotate is None or script is None:
        return None
    return Orientation(rotate=int(rotate[1]) % 360, script=script[1])
