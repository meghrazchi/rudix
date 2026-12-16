"""Dataset validation and reference health (1.8.0, R18-04).

One implementation for the dataset validate endpoint and for the plan step of a run on engine
v2, so both report the same problems:

- ``empty_dataset``: nothing to run.
- ``duplicate``: the same question text twice.
- ``deleted_source``: an expected document is deleted or gone (the foreign key of the single
  expected document is ``SET NULL``; ``expected_sources`` remembers the id). A run reports
  such a question as ``reference_missing`` and does not score it.
- ``reference_stale``: the expected document has a newer version than the one recorded when
  the reference was written (a run reports it as ``reference_missing`` too).
- ``inaccessible_document``: the document belongs to another organization or the launching
  user may not view it.
- ``invalid_language``: a language field outside the supported codes.
- ``behavior_conflict``: ``expected_behavior = refuse`` with an expected answer or sources.

Only the problems that make a run meaningless fail it at plan time (``RUN_FAILING_ISSUES``);
missing and stale references are an item outcome instead.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.evaluations.question_rules import (
    BEHAVIOR_REFUSE,
    LANGUAGES,
    effective_behavior,
    effective_sources,
    source_document_ids,
)
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.evaluation import EvaluationQuestion

UNAVAILABLE_STATUSES = frozenset(
    {
        DocumentStatus.deleted.value,
        DocumentStatus.delete_requested.value,
        DocumentStatus.deleting.value,
        DocumentStatus.blocked.value,
    }
)
REFERENCE_MISSING = "reference_missing"
# The key of an issue that belongs to the dataset, not to one question.
DATASET_KEY = "dataset"
# issue type -> safe run error code, in the order the plan reports them
RUN_FAILING_ISSUES: tuple[tuple[str, str], ...] = (
    ("empty_dataset", "dataset_empty"),
    ("duplicate", "dataset_duplicate_questions"),
    ("inaccessible_document", "dataset_inaccessible_documents"),
    ("invalid_language", "dataset_invalid_language"),
    ("behavior_conflict", "dataset_invalid_rules"),
)
_LANGUAGE_FIELDS = ("question_language", "expected_answer_language", "source_language")


@dataclass(frozen=True)
class QuestionReference:
    """Health of one question's expected references."""

    missing: bool = False
    stale: bool = False
    foreign: bool = False

    @property
    def run_outcome(self) -> str | None:
        return REFERENCE_MISSING if (self.missing or self.stale) else None


def reference_of(
    question: Any, documents: dict[UUID, Document], organization_id: UUID
) -> QuestionReference:
    missing = stale = foreign = False
    for source in effective_sources(question):
        if source.document_id is None:
            continue
        document = documents.get(source.document_id)
        if document is None or document.status in UNAVAILABLE_STATUSES:
            missing = True
        elif document.organization_id != organization_id:
            foreign = True
        elif (
            source.document_version_id is not None
            and document.current_version_id is not None
            and str(document.current_version_id) != source.document_version_id
        ):
            stale = True
    return QuestionReference(missing=missing, stale=stale, foreign=foreign)


async def load_reference_documents(
    session: AsyncSession, questions: Sequence[Any]
) -> dict[UUID, Document]:
    ids: list[UUID] = []
    for question in questions:
        for document_id in source_document_ids(question):
            if document_id not in ids:
                ids.append(document_id)
    if not ids:
        return {}
    result = await session.execute(select(Document).where(Document.id.in_(ids)))
    return {document.id: document for document in result.scalars().all()}


def _issue(question: Any, issue_type: str, detail: str) -> dict[str, str]:
    return {
        "evaluation_question_id": str(question.id) if question is not None else DATASET_KEY,
        "question_preview": question.question[:80] if question is not None else "",
        "issue_type": issue_type,
        "detail": detail,
    }


def _rule_issues(question: Any) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    for name in _LANGUAGE_FIELDS:
        value = getattr(question, name, None)
        if value is not None and value not in LANGUAGES:
            issues.append(_issue(question, "invalid_language", f"{name} is not a supported code"))
    if effective_behavior(question) == BEHAVIOR_REFUSE and question.expected_behavior is not None:
        if (question.expected_answer or "").strip() or effective_sources(question):
            issues.append(
                _issue(
                    question,
                    "behavior_conflict",
                    "expected_behavior is refuse but an expected answer or source is set",
                )
            )
    return issues


async def _denied_documents(
    session: AsyncSession,
    *,
    documents: dict[UUID, Document],
    organization_id: UUID,
    principal: AuthenticatedPrincipal,
) -> set[UUID]:
    own = [doc for doc in documents.values() if doc.organization_id == organization_id]
    allowed = await filter_authorized_documents(
        session,
        principal=principal,
        organization_id=organization_id,
        documents=own,
        action=Action.view,
    )
    allowed_ids = {document.id for document in allowed}
    return {document.id for document in own if document.id not in allowed_ids}


async def validate_questions(
    session: AsyncSession,
    *,
    organization_id: UUID,
    questions: Sequence[EvaluationQuestion],
    principal: AuthenticatedPrincipal | None = None,
) -> list[dict[str, str]]:
    """Every problem of a question list, in question order. ``principal`` adds the check that
    the launching user may view each expected document."""
    if not questions:
        return [_issue(None, "empty_dataset", "The dataset has no questions")]
    documents = await load_reference_documents(session, questions)
    denied: set[UUID] = set()
    if principal is not None and documents:
        denied = await _denied_documents(
            session, documents=documents, organization_id=organization_id, principal=principal
        )
    issues: list[dict[str, str]] = []
    seen: set[str] = set()
    for question in questions:
        normalized = question.question.strip().lower()
        if normalized in seen:
            issues.append(
                _issue(question, "duplicate", "Duplicate question text detected within the dataset")
            )
        seen.add(normalized)
        reference = reference_of(question, documents, organization_id)
        if reference.missing:
            issues.append(
                _issue(question, "deleted_source", "Expected document is deleted or inaccessible")
            )
        if reference.stale:
            issues.append(
                _issue(question, "reference_stale", "Expected document has a newer version")
            )
        if reference.foreign or any(d in denied for d in source_document_ids(question)):
            issues.append(
                _issue(
                    question,
                    "inaccessible_document",
                    "Expected document belongs to a different organization or is not viewable",
                )
            )
        issues.extend(_rule_issues(question))
    return issues


def failing_code(issues: Sequence[dict[str, str]]) -> str | None:
    """The safe run error code for the first problem that fails a run, else None."""
    present = {issue["issue_type"] for issue in issues}
    for issue_type, code in RUN_FAILING_ISSUES:
        if issue_type in present:
            return code
    return None
