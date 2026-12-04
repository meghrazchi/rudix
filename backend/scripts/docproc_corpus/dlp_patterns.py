"""DLP patterns for docproc, generated from the Python definitions (1.5.0, R15-06).

``/v1/normalize-scan`` counts the same DLP findings as ``scan_text_for_dlp``. The Rust
``regex`` crate has no look-around, so the patterns cannot be copied as written: this module
converts each pattern of ``dlp_service._DLP_PATTERNS`` into a Rust pattern plus *guards*.

- A negative lookahead ``(?!X)`` followed by one atom becomes a capture group around the
  atom and a guard ``X``: a match whose group start is followed by ``X`` (matched anchored on
  the rest of the text, exactly where Python evaluates the lookahead) is rejected, and the
  search restarts one character after the rejected match's start. This equals Python's
  backtracking only when the lookahead sits at a fixed offset from the match start, so the
  part of the pattern before every lookahead must be fixed width; the converter checks that.
- ``re.ASCII`` becomes ``(?-u)`` (ASCII ``\\b``, ``\\d``, ``\\s``, ``\\w``).
- In Unicode mode ``\\s`` and ``\\S`` gain U+001C to U+001F, which Python counts as space.
- Plain groups become non-capturing (Python's ``findall`` count does not depend on them).

Anything else (another flag, positive lookahead, lookbehind, a lookahead after a variable
width part, backreferences) raises ``UnsupportedPattern``: the generator fails instead of
emitting a pattern that could count differently. The committed output
(``services/docproc/crates/text/src/dlp_patterns.json``) is checked against this module by
``tests/test_docproc_text_patterns_r15_06.py``, so the two implementations cannot drift.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
PATTERNS_PATH = REPO_ROOT / "services" / "docproc" / "crates" / "text" / "src" / "dlp_patterns.json"
SOURCE = "backend/app/domains/documents/services/dlp_service.py"
GENERATOR = "backend/scripts/docproc_text_parity.py patterns"
_PY_SPACE_EXTRA = "\\x1c-\\x1f"
_ALLOWED_FLAGS = re.UNICODE | re.ASCII


class UnsupportedPattern(ValueError):
    """A DLP pattern this converter cannot translate exactly."""


@dataclass
class _Converted:
    regex: str = ""
    guards: list[dict[str, Any]] = field(default_factory=list)
    groups: int = 0


def _class_end(pattern: str, start: int) -> int:
    """Index just past the character class opening at ``start``."""
    index = start + 1
    if index < len(pattern) and pattern[index] == "^":
        index += 1
    if index < len(pattern) and pattern[index] == "]":
        index += 1
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            raise UnsupportedPattern("nested character class")
        if char == "]":
            return index + 1
        index += 1
    raise UnsupportedPattern("unterminated character class")


def _group_end(pattern: str, start: int) -> int:
    """Index just past the group opening at ``start``."""
    depth = 0
    index = start
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            index = _class_end(pattern, index)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise UnsupportedPattern("unbalanced group")


def _quantifier_end(pattern: str, start: int) -> int:
    index = start
    if index < len(pattern) and pattern[index] in "?*+":
        index += 1
    elif index < len(pattern) and pattern[index] == "{":
        close = pattern.find("}", index)
        if close < 0 or not re.fullmatch(r"\d+(,\d*)?", pattern[index + 1 : close]):
            raise UnsupportedPattern("malformed quantifier")
        index = close + 1
    else:
        return index
    if index < len(pattern) and pattern[index] in "?+":
        index += 1
    return index


def _atom_end(pattern: str, start: int) -> int:
    """Index just past the atom at ``start`` (without its quantifier)."""
    if start >= len(pattern):
        raise UnsupportedPattern("lookahead without an atom")
    char = pattern[start]
    if char == "\\":
        if start + 1 >= len(pattern):
            raise UnsupportedPattern("dangling escape")
        return start + 2
    if char == "[":
        return _class_end(pattern, start)
    if char == "(":
        return _group_end(pattern, start)
    if char in ")|":
        raise UnsupportedPattern("lookahead without an atom")
    return start + 1


def _fixed_width(fragment: str) -> bool:
    """Whether ``fragment`` always matches the same number of characters."""
    index = 0
    while index < len(fragment):
        char = fragment[index]
        if char in "^$":
            index += 1
            continue
        if char == "\\" and fragment[index : index + 2] in ("\\b", "\\B", "\\A", "\\Z"):
            index += 2
            continue
        if char == "|":
            return False
        atom_end = _atom_end(fragment, index)
        if char == "(":
            inner = fragment[index + 1 : atom_end - 1]
            if inner.startswith("?!"):
                index = atom_end
                continue
            inner = inner[2:] if inner.startswith("?:") else inner
            if not _fixed_width(inner):
                return False
        end = _quantifier_end(fragment, atom_end)
        quantifier = fragment[atom_end:end]
        if quantifier and not re.fullmatch(r"\{\d+\}", quantifier):
            return False
        index = end
    return True


def _escape(pattern: str, index: int, *, ascii_mode: bool, in_class: bool) -> str:
    escape = pattern[index : index + 2]
    letter = escape[1]
    if letter.isdigit() and letter != "0":
        raise UnsupportedPattern("backreference")
    if ascii_mode or letter not in "sS":
        return escape
    if letter == "s":
        return f"\\s{_PY_SPACE_EXTRA}" if in_class else f"[\\s{_PY_SPACE_EXTRA}]"
    if in_class:
        raise UnsupportedPattern("\\S inside a character class")
    return f"[^\\s{_PY_SPACE_EXTRA}]"


def _convert_class(pattern: str, start: int, end: int, *, ascii_mode: bool) -> str:
    out: list[str] = []
    index = start
    while index < end:
        if pattern[index] == "\\":
            out.append(_escape(pattern, index, ascii_mode=ascii_mode, in_class=True))
            index += 2
        else:
            out.append(pattern[index])
            index += 1
    return "".join(out)


def _convert(pattern: str, *, ascii_mode: bool, state: _Converted, guard_flags: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "\\":
            out.append(_escape(pattern, index, ascii_mode=ascii_mode, in_class=False))
            index += 2
            continue
        if char == "[":
            end = _class_end(pattern, index)
            out.append(_convert_class(pattern, index, end, ascii_mode=ascii_mode))
            index = end
            continue
        if char != "(":
            out.append(char)
            index += 1
            continue
        end = _group_end(pattern, index)
        inner = pattern[index + 1 : end - 1]
        if inner.startswith("?!"):
            if not _fixed_width(pattern[:index]):
                raise UnsupportedPattern("lookahead after a variable-width part")
            if "(?" in inner[2:]:
                raise UnsupportedPattern("group or look-around inside a lookahead")
            guard = _convert(inner[2:], ascii_mode=ascii_mode, state=_Converted(), guard_flags="")
            atom_end = _atom_end(pattern, end)
            quantifier_end = _quantifier_end(pattern, atom_end)
            state.groups += 1
            group = state.groups
            atom = _convert(
                pattern[end:quantifier_end],
                ascii_mode=ascii_mode,
                state=state,
                guard_flags=guard_flags,
            )
            out.append(f"({atom})")
            state.guards.append({"group": group, "regex": f"{guard_flags}^(?:{guard})"})
            index = quantifier_end
            continue
        if inner.startswith("?"):
            if not inner.startswith("?:"):
                raise UnsupportedPattern("look-around or inline flag")
            body = inner[2:]
        else:
            body = inner
        converted = _convert(body, ascii_mode=ascii_mode, state=state, guard_flags=guard_flags)
        out.append(f"(?:{converted})")
        index = end
    return "".join(out)


def convert_pattern(category: str, compiled: re.Pattern[str]) -> dict[str, Any]:
    """One Python DLP pattern as the Rust pattern, its guards, and its mode."""
    if compiled.flags & ~_ALLOWED_FLAGS:
        raise UnsupportedPattern(f"{category}: unsupported flags")
    ascii_mode = bool(compiled.flags & re.ASCII)
    flags = "(?-u)" if ascii_mode else ""
    state = _Converted()
    body = _convert(compiled.pattern, ascii_mode=ascii_mode, state=state, guard_flags=flags)
    return {
        "category": category,
        "ascii": ascii_mode,
        "regex": f"{flags}{body}",
        "guards": state.guards,
    }


def generate() -> dict[str, Any]:
    """The pattern file docproc embeds, from the live Python definitions."""
    from app.domains.documents.services import dlp_service

    patterns = [convert_pattern(category, regex) for category, regex in dlp_service._DLP_PATTERNS]
    return {
        "source": SOURCE,
        "generator": GENERATOR,
        "patterns": patterns,
        "email_category": dlp_service._DLP_PATTERNS[2][0],
        "email_allowlist_domains": sorted(dlp_service._EMAIL_ALLOWLIST_DOMAINS),
    }


def render() -> str:
    return json.dumps(generate(), indent=2, ensure_ascii=True) + "\n"


def write(path: Path = PATTERNS_PATH) -> Path:
    path.write_text(render(), encoding="utf-8")
    return path


def is_current(path: Path = PATTERNS_PATH) -> bool:
    return path.is_file() and path.read_text(encoding="utf-8") == render()
