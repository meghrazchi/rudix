"""Puts the checked sections together: one list of sources for the whole report."""

from __future__ import annotations

from typing import Any

from app.domains.agents.services.workflows.definitions import TITLES, WorkflowDefinition
from app.domains.chat.services.citation_service import renumber_markers


def build_report(
    definition: WorkflowDefinition, *, sections: list[dict[str, Any]], reading: dict[str, Any]
) -> dict[str, Any]:
    """The run's outcome. Source numbers in the sections, in the plain text, and in
    ``citations`` are the same; a passage that several sections use is listed once."""
    sources: dict[str, int] = {}
    citations: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []
    for section in sections:
        numbers: list[int] = []
        for citation in section["citations"]:
            chunk_id = str(citation["chunk_id"])
            if chunk_id not in sources:
                citations.append(citation)
                sources[chunk_id] = len(citations)
            numbers.append(sources[chunk_id])
        report.append(_numbered(section, numbers))
    answered = [section for section in report if not section["not_found"]]
    return {
        "response": "\n\n".join(
            f"## {section['title']}\n\n{section['body']}" for section in answered
        ),
        "not_found": not answered,
        "citations": citations,
        "confidence": _confidence(answered),
        "report": {
            "workflow_type": definition.workflow_type,
            "sections": report,
            "documents": reading.get("documents") or [],
            "left_out": int(reading.get("left_out") or 0),
            "removed": sum(int(section.get("removed") or 0) for section in sections),
        },
    }


def _numbered(section: dict[str, Any], numbers: list[int]) -> dict[str, Any]:
    """The section with the source numbers of the report in place of its own."""
    found = section["sentence_sources"]
    return {
        "key": section["key"],
        "title": TITLES[section["key"]],
        # With sentence sources the text has no markers; a bracketed number in it is text.
        "body": section["body"]
        if found is not None
        else renumber_markers(section["body"], numbers),
        "not_found": section["not_found"],
        "reason": section["reason"],
        "sources": list(dict.fromkeys(numbers)),
        "sentence_sources": None
        if found is None
        else [
            {
                **item,
                "citation_numbers": [numbers[number - 1] for number in item["citation_numbers"]],
            }
            for item in found
        ],
        "confidence": section["confidence"],
    }


def _confidence(answered: list[dict[str, Any]]) -> dict[str, Any]:
    """The report is as sure as its weakest section."""
    scored = [
        item["confidence"] for item in answered if item["confidence"].get("score") is not None
    ]
    return dict(min(scored, key=lambda item: float(item["score"]))) if scored else {}
