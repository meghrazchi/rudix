"""Export of a dataset's questions in the import format (1.8.0, R18-04).

``GET /evaluation-sets/{id}/export`` returns the live questions, or with ``version_number`` the
questions of that published version's snapshot. Every question rule field is included, so the
text can be imported again.
"""

from __future__ import annotations

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.evaluations.dataset_io import export_questions
from app.domains.evaluations.dataset_snapshot import question_from_entry
from app.domains.evaluations.question_rules import snapshot_questions
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.schemas.evaluations import ExportCasesResponse
from app.models.enums import OrganizationRole

router = APIRouter(prefix="/evaluation-sets", tags=["evaluation-sets"])
_repository = EvaluationRepository()


@router.get("/{evaluation_set_id}/export", response_model=ExportCasesResponse)
async def export_evaluation_cases(
    evaluation_set_id: str,
    principal: Annotated[
        AuthenticatedPrincipal,
        Depends(
            require_roles(
                OrganizationRole.owner.value,
                OrganizationRole.admin.value,
                OrganizationRole.member.value,
            )
        ),
    ],
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    fmt: Annotated[Literal["csv", "json"], Query(alias="format")] = "json",
    version_number: Annotated[int | None, Query(ge=1)] = None,
) -> ExportCasesResponse:
    not_found = HTTPException(
        status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation set not found"
    )
    try:
        organization_id = UUID(str(principal.organization_id))
        parsed_id = UUID(evaluation_set_id)
    except ValueError as exc:
        raise not_found from exc
    evaluation_set = await _repository.get_evaluation_set(
        db_session, evaluation_set_id=parsed_id, organization_id=organization_id
    )
    if evaluation_set is None:
        raise not_found
    if version_number is None:
        questions = await _repository.list_all_evaluation_questions(
            db_session, evaluation_set_id=parsed_id
        )
    else:
        versions = await _repository.list_dataset_versions(db_session, evaluation_set_id=parsed_id)
        version = next((v for v in versions if v.version_number == version_number), None)
        if version is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Dataset version not found"
            )
        entries = snapshot_questions(version.snapshot)
        if entries is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This version was published before snapshots held questions",
            )
        built = (question_from_entry(entry, parsed_id) for entry in entries)
        questions = [question for question in built if question is not None]
    return ExportCasesResponse(
        evaluation_set_id=str(parsed_id),
        format=fmt,
        version_number=version_number,
        question_count=len(questions),
        data=export_questions(list(questions), fmt),
    )
