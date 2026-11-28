"""Documentation hygiene: relative links resolve and doc numbers are unique (R10-06)."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_DIR = REPO_ROOT / "docs"

_ROOT_FILES = (
    "README.md",
    "backend/README.md",
    "frontend/README.md",
    "sdk/typescript/README.md",
    "ci/load/README.md",
)
_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]*`")
_PREFIX_RE = re.compile(r"^(\d{2})_")


def _markdown_files() -> list[Path]:
    files = [REPO_ROOT / name for name in _ROOT_FILES if (REPO_ROOT / name).is_file()]
    files.extend(sorted(DOCS_DIR.rglob("*.md")))
    return files


def is_stub(path: Path) -> bool:
    """A stub is a file under 10 lines that says it moved."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return len(lines) < 10 and "Moved" in "\n".join(lines)


def extract_links(text: str) -> list[str]:
    """Link targets in Markdown text, skipping code fences and inline code."""
    links: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _LINK_RE.finditer(_INLINE_CODE_RE.sub("", line)):
            links.append(match.group(1).strip("<>"))
    return links


def is_checkable(target: str) -> bool:
    if not target or target.startswith("#"):
        return False
    lowered = target.lower()
    return not lowered.startswith(("http://", "https://", "mailto:", "//"))


def find_broken_links(path: Path) -> list[str]:
    broken: list[str] = []
    for target in extract_links(path.read_text(encoding="utf-8")):
        if not is_checkable(target):
            continue
        relative = target.split("#", 1)[0].split("?", 1)[0]
        if not relative:
            continue
        resolved = (path.parent / relative).resolve()
        if not resolved.exists():
            broken.append(target)
    return broken


def duplicate_prefixes(directory: Path) -> dict[str, list[str]]:
    by_prefix: dict[str, list[str]] = defaultdict(list)
    for path in sorted(directory.glob("*.md")):
        match = _PREFIX_RE.match(path.name)
        if match and not is_stub(path):
            by_prefix[match.group(1)].append(path.name)
    return {prefix: names for prefix, names in by_prefix.items() if len(names) > 1}


def test_markdown_files_are_found() -> None:
    assert len(_markdown_files()) > 20


@pytest.mark.parametrize("path", _markdown_files(), ids=lambda p: str(p.relative_to(REPO_ROOT)))
def test_relative_links_resolve(path: Path) -> None:
    assert find_broken_links(path) == []


def test_docs_numbers_are_unique() -> None:
    assert duplicate_prefixes(DOCS_DIR) == {}


def test_moved_stubs_are_recognised() -> None:
    names = ("16_CHUNKING_OBSERVABILITY.md", "23_MULTILINGUAL_DOCUMENTATION_HELP_ROLLOUT.md")
    for name in names:
        assert is_stub(DOCS_DIR / name)


def test_extract_links_ignores_code_and_external() -> None:
    text = (
        '[a](./x.md) ![img](y.png "t") [web](https://e.com) `[c](z.md)`\n'
        "```\n[d](w.md)\n```\n[anchor](#top) [frag](x.md#s)\n"
    )
    links = extract_links(text)
    assert links == ["./x.md", "y.png", "https://e.com", "#top", "x.md#s"]
    assert [t for t in links if is_checkable(t)] == ["./x.md", "y.png", "x.md#s"]


def test_checker_detects_broken_link_and_duplicate(tmp_path: Path) -> None:
    doc = tmp_path / "a.md"
    doc.write_text("[ok](a.md) [bad](missing.md#x)\n", encoding="utf-8")
    assert find_broken_links(doc) == ["missing.md#x"]
    (tmp_path / "01_A.md").write_text("# A\n" * 12, encoding="utf-8")
    (tmp_path / "01_B.md").write_text("# B\n" * 12, encoding="utf-8")
    (tmp_path / "02_C.md").write_text("# Moved\nsee x\n", encoding="utf-8")
    (tmp_path / "02_D.md").write_text("# D\n" * 12, encoding="utf-8")
    assert duplicate_prefixes(tmp_path) == {"01": ["01_A.md", "01_B.md"]}
