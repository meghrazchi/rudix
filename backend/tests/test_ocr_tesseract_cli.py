"""The Tesseract program behind a fake ``subprocess.run``; needs no Tesseract."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.domains.documents.ocr import tesseract_cli as cli
from app.domains.documents.ocr.languages import for_script, guess_language, usable
from app.workers.ingestion import temp_files

PIXELS = np.full((10, 20), 200, dtype=np.uint8)
HEADER = "level\tpage\tblock\tpar\tline\tword\tleft\ttop\twidth\theight\tconf\ttext"
TSV = "\n".join(
    [
        HEADER,
        "4\t1\t1\t1\t1\t0\t1\t2\t9\t9\t-1\t",
        "5\t1\t1\t1\t2\t1\t10\t20\t30\t5\t96.5\tHello",
        "5\t1\t1\t1\t2\t2\t45\t20\t30\t5\t-1\tworld",
        "5\t1\t1\t1\t2\t3\t80\t20\t30\t5\t95\t ",
        "broken line",
    ]
)


class _Program:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.answer: Any = SimpleNamespace(returncode=0, stdout=b"")
        self.images: list[bytes] = []

    def __call__(self, command: list[str], **options: Any) -> Any:
        self.calls.append((command, options))
        if command[1].endswith(".pgm"):
            self.images.append(Path(command[1]).read_bytes())
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    def says(self, text: str, status: int = 0) -> None:
        self.answer = SimpleNamespace(returncode=status, stdout=text.encode())


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Program]:
    fake = _Program()
    monkeypatch.setattr(cli.subprocess, "run", fake)
    monkeypatch.setattr(cli.shutil, "which", lambda _: "/bin/tesseract")
    cli.installed_languages.cache_clear()
    yield fake
    cli.installed_languages.cache_clear()


def test_recognize_reads_words_and_removes_the_image(program: _Program, tmp_path: Path) -> None:
    program.says(TSV)
    words = cli.recognize(PIXELS, languages=["eng", "deu"], dpi=199.6, folder=str(tmp_path))
    assert words == [
        cli.Word("Hello", (10, 20, 40, 25), 0.965, (1, 1, 2)),
        cli.Word("world", (45, 20, 75, 25), 0.0, (1, 1, 2)),
    ]
    command, options = program.calls[0]
    assert command[2:] == ["-", "-l", "eng+deu", "--psm", "3", "--dpi", "200", "tsv"]
    assert program.images == [b"P5 20 10 255\n" + PIXELS.tobytes()]
    assert Path(command[1]).name.startswith(temp_files.PREFIX) and not list(tmp_path.iterdir())
    assert options["timeout"] is None and options["env"]["OMP_THREAD_LIMIT"] == "1"


def test_the_program_gets_no_secrets(program: _Program, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    program.says(TSV)
    cli.recognize(PIXELS, languages=["eng"], dpi=200)
    assert "secret" not in program.calls[0][1]["env"].values()


@pytest.mark.parametrize("languages", [[], ["eng", "../x"], ["-l"]])
def test_bad_language_codes_never_reach_the_program(
    program: _Program, languages: list[str]
) -> None:
    with pytest.raises(cli.TesseractError, match="invalid language code"):
        cli.recognize(PIXELS, languages=languages, dpi=200)
    assert program.calls == []


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (subprocess.TimeoutExpired("tesseract", 5), "timed out"),
        (FileNotFoundError("private path"), "did not start: FileNotFoundError"),
        (SimpleNamespace(returncode=1, stdout=b""), "status 1"),
    ],
)
def test_failures_have_safe_messages(program: _Program, answer: Any, message: str) -> None:
    program.answer = answer
    with pytest.raises(cli.TesseractError, match=message) as error:
        cli.recognize(PIXELS, languages=["eng"], dpi=200, timeout=5)
    assert "private" not in str(error.value)
    assert cli.detect_orientation(PIXELS, dpi=200) is None
    assert cli.installed_languages() == frozenset()


def test_installed_languages(program: _Program, monkeypatch: pytest.MonkeyPatch) -> None:
    program.says("List of available languages (3):\neng\nara\n\nosd\n")
    assert cli.installed_languages() == {"eng", "ara", "osd"}
    assert cli.installed_languages() and len(program.calls) == 1
    cli.installed_languages.cache_clear()
    monkeypatch.setattr(cli.shutil, "which", lambda _: None)
    assert cli.installed_languages() == frozenset() and len(program.calls) == 1


def test_detect_orientation(program: _Program) -> None:
    program.says("Page number: 0\nRotate: 180\nScript: Arabic\n")
    assert cli.detect_orientation(PIXELS, dpi=200) == cli.Orientation(180, "Arabic")
    program.says("Too few characters")
    assert cli.detect_orientation(PIXELS, dpi=200) is None


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("The state of the pump is checked for the report", "eng"),
        ("Der Motor und die Pumpe werden auf dem Hof geprüft", "deu"),
        ("La pompe est dans le hall et les joints sont au sec", "fra"),
        ("El motor y las juntas del armario se revisan con el jefe", "spa"),
        ("يتم الفحص في المحطة على أن هذا التقرير من كل سنة", "ara"),
        ("این گزارش را هر سال در دفتر ثبت و برای مدیر می چاپ شود", "fas"),
        ("12 34 56", None),
        ("the the der die und of", None),
    ],
)
def test_guess_language(text: str, language: str | None) -> None:
    assert guess_language(text) == language


def test_languages_that_are_not_installed_are_not_tried() -> None:
    assert usable(["deu", "eng"], frozenset({"eng"})) == ["eng"]
    assert for_script("Arabic", frozenset({"ara"})) == ["ara"]
    assert for_script("Latin", frozenset({"eng"})) == []
