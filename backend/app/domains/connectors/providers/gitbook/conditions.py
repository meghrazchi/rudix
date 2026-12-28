"""Leaves the conditional blocks of a page out of its Markdown.

GitBook writes them as ``{% if visitor.claims.staff %}`` to ``{% endif %}``. The same words inside
code are an example, not a condition. One pass over the lines, a second one at most.
"""

from __future__ import annotations

import re

_TAG = re.compile(r"\{%-?[ \t]{0,20}(if|endif)\b")
_FENCE = re.compile(r"[\s>*+\-\d.)]*(`{3,}|~{3,})(.*)", re.DOTALL)


def _outside(line: str, depth: int) -> tuple[str, int]:
    """The part of a line that is in no condition, and how many are open after it."""
    kept: list[str] = []
    at = looked = ticks = 0
    for tag in _TAG.finditer(line):
        ticks += line.count("`", looked, tag.start())
        looked = tag.start()
        if tag.start() < at or ticks % 2:
            continue
        if depth == 0:
            kept.append(line[at : tag.start()])
        depth = depth + 1 if tag[1] == "if" else max(0, depth - 1)
        end = line.find("%}", tag.end())
        # A tag without its end hides the rest of the line.
        at = len(line) if end < 0 else end + 2
    if depth == 0:
        kept.append(line[at:])
    return "".join(kept), depth


def _read(text: str, *, with_code: bool) -> tuple[str, bool]:
    """The text outside of conditions, and whether every code block was closed."""
    kept: list[str] = []
    depth = 0
    fence = ""
    for line in text.splitlines(keepends=True):
        mark = _FENCE.fullmatch(line) if with_code else None
        if fence:
            if mark and mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif mark and "`" not in mark[2]:
            fence = mark[1]
        else:
            left, depth = _outside(line, depth)
            # A line with nothing but a tag leaves no empty line behind.
            joins = bool(kept) and not kept[-1].endswith("\n")
            if left and (left.strip() or not line.strip() or joins):
                kept.append(left)
            continue
        if depth == 0:
            kept.append(line)
    return "".join(kept), not fence


def without_conditional_blocks(text: str) -> str:
    """An ``if`` that is never closed hides the rest of the page. When the code blocks are not
    clear, every condition counts."""
    if "{%" not in text:
        return text
    found, clear = _read(text, with_code=True)
    return found if clear else _read(text, with_code=False)[0]
