"""Runbook command check (R10-05): paths and make targets named in operator docs exist.

Covers ``docs/runbooks/*.md``, docs/17, docs/27, and docs/28. A path starting with
``scripts/``, ``deploy/scripts/``, or ``backend/scripts/`` must exist relative to the
repository root; a bare ``scripts/<file>`` may also live in ``backend/scripts`` because the
backend commands run from ``backend/``. Every ``make <target>`` (also ``make -C dir target``)
must be a target of the root ``Makefile`` or ``backend/Makefile``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
FILES = sorted(
    [
        *(DOCS / "runbooks").glob("*.md"),
        *DOCS.glob("17_*.md"),
        *DOCS.glob("27_*.md"),
        *DOCS.glob("28_*.md"),
    ]
)
# A path is a run of path characters that starts at a word boundary (not after "/" or ".").
_PATH = re.compile(
    r"(?<![\w./-])((?:deploy/scripts|backend/scripts|scripts)/[A-Za-z0-9_./-]*[A-Za-z0-9_])"
)
_MAKE = re.compile(
    r"(?<![\w./-])make((?:\s+-[A-Za-z]\s+\S+)*)\s+([a-z][a-z0-9_-]*)(?=[\s`'\";)|&]|$)"
)
_TARGET = re.compile(r"^([A-Za-z0-9_.-]+(?:\s+[A-Za-z0-9_.-]+)*)\s*:(?!=)", re.MULTILINE)
# Words after "make" in prose or in other tools' output, not Makefile targets.
_PROSE = frozenset({"sure", "it", "a", "the", "that", "this", "your", "each", "an", "no", "any"})


def _makefile_targets() -> set[str]:
    targets: set[str] = set()
    for makefile in (REPO / "Makefile", REPO / "backend" / "Makefile"):
        for match in _TARGET.finditer(makefile.read_text()):
            targets.update(name for name in match.group(1).split() if not name.startswith("."))
    return targets


def _exists(path: str) -> bool:
    candidates = [REPO / path]
    if path.startswith("scripts/"):
        candidates.append(REPO / "backend" / path)
    return any(candidate.exists() for candidate in candidates)


def _code_lines(text: str) -> list[tuple[int, str]]:
    return list(enumerate(text.splitlines(), start=1))


def test_the_documents_under_check_exist() -> None:
    names = {path.name for path in FILES}
    assert {"README.md", "BACKUP_AND_RESTORE.md"} <= names
    assert any(name.startswith("17_") for name in names)
    assert any(name.startswith("27_") for name in names)
    assert any(name.startswith("28_") for name in names)


def test_makefile_targets_are_parsed() -> None:
    targets = _makefile_targets()
    assert {"up", "migrate", "test", "lint", "check-all"} <= targets
    assert "make" not in targets


@pytest.mark.parametrize("doc", FILES, ids=lambda path: path.name)
def test_script_paths_named_in_the_doc_exist(doc: Path) -> None:
    missing = sorted(
        {
            f"{doc.name}:{number}: {match.group(1)}"
            for number, line in _code_lines(doc.read_text())
            for match in _PATH.finditer(line)
            if "<" not in match.group(1) and not _exists(match.group(1).rstrip("/."))
        }
    )
    assert missing == []


@pytest.mark.parametrize("doc", FILES, ids=lambda path: path.name)
def test_make_targets_named_in_the_doc_exist(doc: Path) -> None:
    targets = _makefile_targets()
    missing = sorted(
        {
            f"{doc.name}:{number}: make {match.group(2)}"
            for number, line in _code_lines(doc.read_text())
            for match in _MAKE.finditer(line)
            if match.group(2) not in targets and match.group(2) not in _PROSE
        }
    )
    assert missing == []


def test_the_checker_finds_a_missing_path_and_target() -> None:
    assert not _exists("scripts/no_such_script.py")
    assert _exists("deploy/scripts/check_deploy_env.sh")
    assert _exists("scripts/partition_table.py")
    line = "run `make no-such-target` then `make -C backend test`"
    found = [match.group(2) for match in _MAKE.finditer(line)]
    assert found == ["no-such-target", "test"]
    assert "no-such-target" not in _makefile_targets()
    assert [m.group(1) for m in _PATH.finditer("see ./scripts/x.py and deploy/scripts/a.sh")] == [
        "deploy/scripts/a.sh"
    ]
