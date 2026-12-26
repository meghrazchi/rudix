"""Building question rows from import rows, and applying rule fields (1.8.0, R18-04).

Kept out of the repository so that module stays small. ``documents`` maps every document the
import may refer to (the caller checked access) to its current version id, which is recorded
on each imported reference so a later re-version is detected as stale.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.domains.evaluations.dataset_io import parse_rule_fields, referenced_document_ids
from app.domains.evaluations.question_rules import ExpectedSource, sync_reference_fields
from app.models.evaluation import EvaluationQuestion

RULE_NAMES = ("expected_behavior", "required_facts", "forbidden_content", "weight", "split")


def apply_rules(question: EvaluationQuestion, rules: dict, *, legacy_touched: bool) -> None:
    """The additive rule fields; references stay in step with the legacy pair."""
    for name in RULE_NAMES:
        if name in rules:
            setattr(question, name, rules[name])
    sources: list[ExpectedSource] | None = rules.get("expected_sources")
    sync_reference_fields(question, sources=sources, legacy_touched=legacy_touched)


def _page(row: dict[str, Any]) -> int | None:
    raw = row.get("expected_page_number") or row.get("page")
    if not raw:
        return None
    try:
        page = int(str(raw).strip())
    except (ValueError, TypeError):
        return None
    return page if page >= 1 else None


def _tags(row: dict[str, Any]) -> list[str]:
    raw = row.get("tags")
    if isinstance(raw, list):
        return [t.strip() for t in raw if isinstance(t, str) and t.strip()]
    if raw:
        return [t.strip() for t in str(raw).split(",") if t.strip()]
    return []


def _with_versions(
    rules: dict[str, Any], page: int | None, documents: Mapping[UUID, str | None]
) -> None:
    """Record the current document version on every imported reference."""
    sources: list[ExpectedSource] | None = rules.get("expected_sources")
    document_id = rules.get("expected_document_id")
    if sources is None and isinstance(document_id, UUID):
        sources = [ExpectedSource(document_id=document_id, page_number=page)]
    if sources is None:
        return
    rules["expected_sources"] = [
        ExpectedSource(
            document_id=s.document_id,
            page_number=s.page_number,
            chunk_id=s.chunk_id,
            document_version_id=s.document_version_id
            or (documents.get(s.document_id) if s.document_id is not None else None),
        )
        for s in sources
    ]


def build_import_question(
    evaluation_set_id: UUID,
    row: dict[str, Any],
    index: int,
    *,
    documents: Mapping[UUID, str | None],
) -> tuple[EvaluationQuestion | None, str | None]:
    """The question of one import row, or the error that skips the row."""
    rules, problems = parse_rule_fields(row)
    if any(d not in documents for d in referenced_document_ids(rules)):
        problems.append("expected document not found")
    if problems:
        return None, f"Row {index + 1}: {'; '.join(problems)}"
    raw_answer = row.get("expected_answer") or row.get("answer")
    difficulty = str(row.get("difficulty") or "").strip().lower()
    page = _page(row)
    tags = _tags(row)
    question = EvaluationQuestion(
        evaluation_set_id=evaluation_set_id,
        question=str(row.get("question", "")).strip(),
        expected_answer=str(raw_answer).strip() if raw_answer else None,
        expected_page_number=page,
        difficulty=difficulty if difficulty in {"easy", "medium", "hard"} else None,
        metadata_json={"tags": tags} if tags else {},
        expected_document_id=rules.get("expected_document_id"),
    )
    _with_versions(rules, page, documents)
    apply_rules(
        question,
        rules,
        legacy_touched=question.expected_document_id is not None or page is not None,
    )
    return question, None
