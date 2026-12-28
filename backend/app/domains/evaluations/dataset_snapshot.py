"""Questions of a dataset version snapshot as detached model objects (1.8.0, R18-04)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.evaluation import EvaluationQuestion

_SNAPSHOT_FIELDS = (
    "question",
    "expected_answer",
    "expected_page_number",
    "difficulty",
    "question_language",
    "expected_answer_language",
    "source_language",
    "translation_notes",
    "expected_behavior",
    "required_facts",
    "forbidden_content",
    "weight",
    "split",
)


def _uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except ValueError:
        return None


def question_from_entry(
    entry: dict[str, Any], evaluation_set_id: UUID
) -> EvaluationQuestion | None:
    """A detached question built from a snapshot entry (never added to a session)."""
    question_id = _uuid(entry.get("id"))
    if question_id is None or not isinstance(entry.get("question"), str):
        return None
    document_id = (
        _uuid(entry.get("expected_document_id")) if entry.get("expected_document_id") else None
    )
    metadata = entry.get("metadata")
    return EvaluationQuestion(
        id=question_id,
        evaluation_set_id=evaluation_set_id,
        expected_document_id=document_id,
        expected_sources=entry.get("expected_sources"),
        metadata_json=dict(metadata) if isinstance(metadata, dict) else {},
        **{name: entry.get(name) for name in _SNAPSHOT_FIELDS},
    )
