"""Shapes of result parts. Text for people is in the pages: parts hold data and codes."""

from __future__ import annotations

from typing import Any

from app.domains.automations.recipes.base import Answer, Citation, Part, SourceRef
from app.models.automation_result import AutomationPartType


def _citation(citation: Citation) -> dict[str, Any]:
    return {
        "index": citation.index,
        "document_id": str(citation.document_id),
        "chunk_id": str(citation.chunk_id) if citation.chunk_id else None,
        "filename": citation.filename,
        "page": citation.page,
        "snippet": citation.snippet,
    }


def answer_part(answer: Answer, *, role: str) -> Part:
    """Text of a model with every document the model was given."""
    cited = {citation.document_id for citation in answer.citations}
    return Part(
        type=AutomationPartType.text,
        content={
            "role": role,
            "text": answer.text,
            "citations": [_citation(citation) for citation in answer.citations],
        },
        sources=tuple(
            SourceRef(document_id, cited=document_id in cited)
            for document_id in answer.document_ids
        ),
    )


def notice_part(code: str, **values: Any) -> Part:
    """A fixed sentence of the page, such as "I could not find this in your sources"."""
    return Part(type=AutomationPartType.text, content={"role": "notice", "code": code, **values})


def figure_part(name: str, value: int) -> Part:
    """A number that belongs to no single document."""
    return Part(type=AutomationPartType.figures, content={"name": name, "value": value})
