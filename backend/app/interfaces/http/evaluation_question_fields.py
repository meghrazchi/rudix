"""Question rule fields on the dataset builder routes (1.8.0, R18-04).

Turns the additive request fields into what the repository stores: validated sources (every
expected document must be one the caller may use, as for the single expected document), the
document version recorded with each reference (so a later re-version is detected), and the
rule values that were set. Kept apart from ``evaluation_sets.py`` to keep that module small.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import ensure_document_ids_access
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.evaluations.dataset_io import collect_import_document_ids, parse_import_rows
from app.domains.evaluations.question_rules import (
    ExpectedSource,
    clean_text_list,
    effective_sources,
    parse_source,
    parse_sources,
    rewrite_first_source,
)
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import (
    CreateEvaluationQuestionRequest,
    ExpectedSourceModel,
    UpdateEvaluationQuestionRequest,
)
from app.models.evaluation import EvaluationQuestion

_document_repository = DocumentRepository()
_RULE_NAMES = ("expected_behavior", "required_facts", "forbidden_content", "weight", "split")


def sources_response(question: EvaluationQuestion) -> list[ExpectedSourceModel]:
    return [ExpectedSourceModel(**source.to_json()) for source in effective_sources(question)]


async def _with_versions(
    sources: list[ExpectedSource],
    *,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
) -> list[ExpectedSource]:
    """Check the caller may use every expected document (404 otherwise) and record the
    current version of each one on its reference."""
    ids = [source.document_id for source in sources if source.document_id is not None]
    if not ids:
        return sources
    parsed = await ensure_document_ids_access(
        document_ids=[str(document_id) for document_id in ids],
        principal=principal,
        db_session=db_session,
    )
    organization_id = UUID(str(principal.organization_id))
    documents = await _document_repository.get_documents_by_ids(
        db_session, document_ids=parsed, organization_id=organization_id
    )
    versions = {
        document.id: str(document.current_version_id)
        for document in documents
        if document.current_version_id is not None
    }
    return [
        ExpectedSource(
            document_id=source.document_id,
            page_number=source.page_number,
            chunk_id=source.chunk_id,
            document_version_id=source.document_version_id
            or (versions.get(source.document_id) if source.document_id else None),
        )
        for source in sources
    ]


def _parsed(models: list[ExpectedSourceModel]) -> list[ExpectedSource]:
    parsed = [parse_source(model.model_dump()) for model in models]
    return [source for source in parsed if source is not None]


async def question_rules(
    payload: CreateEvaluationQuestionRequest | UpdateEvaluationQuestionRequest,
    *,
    legacy_document_id: UUID | None,
    legacy_page: int | None,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
    existing_ref: tuple[UUID, UUID] | None = None,
) -> dict[str, Any]:
    """The ``rules`` argument of the repository create and update calls.

    Explicit ``expected_sources`` win. Otherwise a single expected document is stored as one
    source with its version, which is what remembers the document after a delete."""
    fields_set = payload.model_fields_set
    rules: dict[str, Any] = {}
    existing = None
    if existing_ref is not None and legacy_document_id is not None:
        # An edit of the document: it keeps the page, and the other sources, it had.
        existing = await EvaluationRepository().get_evaluation_question(
            db_session, evaluation_question_id=existing_ref[1], evaluation_set_id=existing_ref[0]
        )
    existing_sources = parse_sources(existing.expected_sources) if existing is not None else []
    if legacy_page is None and existing is not None:
        legacy_page = existing.expected_page_number  # the edit keeps the page it had
    if payload.expected_sources is not None:
        rules["expected_sources"] = await _with_versions(
            _parsed(payload.expected_sources), principal=principal, db_session=db_session
        )
    elif legacy_document_id is not None and existing_sources:
        # A question with several sources: the edit only rewrites the first one.
        merged, index = rewrite_first_source(existing_sources, legacy_document_id, legacy_page)
        if merged and merged[index].document_version_id is None:
            merged[index] = (
                await _with_versions([merged[index]], principal=principal, db_session=db_session)
            )[0]
        rules["expected_sources"] = merged
    elif legacy_document_id is not None:
        rules["expected_sources"] = await _with_versions(
            [ExpectedSource(document_id=legacy_document_id, page_number=legacy_page)],
            principal=principal,
            db_session=db_session,
        )
    for name in _RULE_NAMES:
        if name not in fields_set:
            continue
        value = getattr(payload, name)
        rules[name] = (
            clean_text_list(value) if name in ("required_facts", "forbidden_content") else value
        )
    return rules


async def importable_documents(
    rows: list[Any], *, principal: AuthenticatedPrincipal, db_session: AsyncSession
) -> dict[UUID, str | None]:
    """The documents an import refers to that the caller may use (the same policy check as
    create and update), each with its current version id. An id the caller cannot use is not
    in the result, and the row that names it is reported as an error (not a 404 for the
    batch)."""
    ids = sorted(collect_import_document_ids(rows), key=str)
    if not ids:
        return {}
    try:
        allowed = await ensure_document_ids_access(
            document_ids=[str(i) for i in ids], principal=principal, db_session=db_session
        )
    except HTTPException:
        # One unusable document must not hide the others: check them one by one.
        allowed = []
        for document_id in ids:
            try:
                allowed += await ensure_document_ids_access(
                    document_ids=[str(document_id)], principal=principal, db_session=db_session
                )
            except HTTPException:
                continue
    if not allowed:
        return {}
    documents = await _document_repository.get_documents_by_ids(
        db_session,
        document_ids=sorted(allowed, key=str),
        organization_id=UUID(str(principal.organization_id)),
    )
    return {
        document.id: str(document.current_version_id) if document.current_version_id else None
        for document in documents
    }


async def prepare_import(
    raw_data: str, fmt: str, *, principal: AuthenticatedPrincipal, db_session: AsyncSession
) -> tuple[tuple[list[Any], list[str]], dict[UUID, str | None]]:
    """The payload parsed once, and the documents it may refer to."""
    parsed = parse_import_rows(raw_data, fmt)
    documents = await importable_documents(parsed[0], principal=principal, db_session=db_session)
    return parsed, documents


def ensure_publishable(question_count: int) -> None:
    """A version snapshot holds every question, so its size is capped (409 above)."""
    limit = settings.evaluation_max_snapshot_questions
    if question_count > limit:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A dataset with more than {limit} questions cannot be published",
        )
