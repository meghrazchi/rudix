"""Splits the one generated answer into the sections of the report.

Every section keeps its own text, where its sentences stand in it, and the chunks behind them.
The source check then reads only the chunks a section cites, not everything that was found.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from app.domains.agents.services.workflows.definitions import OVERVIEW, WorkflowDefinition
from app.domains.chat.services.answer_sentences import segments, utf16_length
from app.domains.chat.services.sentence_sources import SourceRange

REASON_NOTHING_FOUND = "nothing_found"
REASON_NO_SOURCE = "no_source"
_HEADING_RE = re.compile(r"[ \t]*#{1,6}[ \t]+(.+)")


def _heading(line: str) -> str:
    found = _HEADING_RE.match(line)
    return found.group(1).strip(" \t\r\n#*:_").casefold() if found else ""


def _spans(definition: WorkflowDefinition, answer: str) -> dict[str, tuple[int, int]]:
    """Where the text of each section starts and ends. Text in front of the first heading is
    an introduction and left out; without any heading everything is one section."""
    keys = {section.title.casefold(): section.key for section in definition.sections}
    starts: dict[str, tuple[int, int]] = {}
    position = 0
    for line in answer.splitlines(keepends=True):
        key = keys.get(_heading(line))
        if key is not None and key not in starts:
            starts[key] = (position, position + len(line))
        position += len(line)
    if not starts:
        return {OVERVIEW: (0, len(answer))}
    ends = [*[start for start, _ in starts.values()][1:], len(answer)]
    return {key: (body, end) for (key, (_, body)), end in zip(starts.items(), ends, strict=True)}


def empty_draft(key: str, reason: str | None) -> dict[str, Any]:
    return {"key": key, "body": "", "not_found": True, "reason": reason, "chunk_ids": []}


def split_report(
    definition: WorkflowDefinition,
    *,
    answer: str,
    ranges: Sequence[SourceRange] | None,
    cited: list[str],
) -> list[dict[str, Any]]:
    """One draft per section, in the order of the definition. ``ranges`` and ``cited`` belong
    to the whole answer; ``ranges`` is ``None`` when sentence sources are off."""
    spans = _spans(definition, answer)
    keys = [OVERVIEW] if OVERVIEW in spans else [section.key for section in definition.sections]
    return [
        _draft(key, answer, spans[key], ranges, cited)
        if key in spans
        else empty_draft(key, REASON_NOTHING_FOUND)
        for key in keys
    ]


def _draft(
    key: str,
    answer: str,
    span: tuple[int, int],
    ranges: Sequence[SourceRange] | None,
    cited: list[str],
) -> dict[str, Any]:
    raw = answer[span[0] : span[1]]
    body = raw.strip()
    if not body:
        return empty_draft(key, REASON_NOTHING_FOUND)
    draft = {"key": key, "body": body, "not_found": False, "reason": None}
    if ranges is None:
        return {**draft, "chunk_ids": cited, "ranges": None}
    begin = utf16_length(answer[: span[0] + len(raw) - len(raw.lstrip())])
    end = begin + utf16_length(body)
    own = [item for item in ranges if begin <= item.start and item.end <= end]
    if not own:
        # No sentence has a source, for example "There are no contradictions."
        return empty_draft(key, REASON_NO_SOURCE)
    sentences = sum(1 for item in segments(body) if item.kind != "heading")
    linked = list(dict.fromkeys(chunk for item in own for chunk in item.chunk_ids))
    return {
        **draft,
        # A sentence without a link may rest on any cited chunk: the check then sees them all.
        "chunk_ids": linked if len(own) >= sentences else list(dict.fromkeys([*linked, *cited])),
        "ranges": [
            {
                "start": item.start - begin,
                "end": item.end - begin,
                "chunk_ids": list(item.chunk_ids),
            }
            for item in own
        ],
    }
