"""Items, export and comparison of evaluation runs (R18-09). D21 applies to every route."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.models import AuthenticatedPrincipal
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.evaluations.dataset_io import csv_safe
from app.domains.evaluations.repositories import run_api as repo
from app.domains.evaluations.schemas.run_api import (
    ComparisonItem,
    ComparisonItemListResponse,
    RunItemListResponse,
    RunItemResponse,
    RunItemResult,
    RunItemReview,
)
from app.domains.evaluations.services import run_comparison
from app.domains.evaluations.services.source_access import SourceAccess
from app.interfaces.http.evaluation_access import (
    DbSession,
    EvaluationLimit,
    EvaluationReadLimit,
    ViewPrincipal,
    actor_user_of,
    load_run,
    organization_of,
    parse_id,
    request_id_of,
)
from app.models.enums import EvaluationRunItemStatus
from app.models.evaluation import EvaluationResult, EvaluationRun
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/evaluations/runs", tags=["evaluations"])
audit_log_service = AuditLogService()
_EXPORT_BATCH = 200
_CSV_COLUMNS = (
    "item_id",
    "evaluation_question_id",
    "question",
    "target_index",
    "trial",
    "status",
    "error_code",
    "generated_answer",
    "answer_restricted",
    "retrieval_score",
    "faithfulness_score",
    "citation_accuracy_score",
    "answer_relevance_score",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "cost_usd",
)


def _result_body(result: EvaluationResult, access: SourceAccess) -> tuple[dict[str, Any], bool]:
    details, restricted = access.redact(result.details)
    body = {
        "evaluation_result_id": str(result.id),
        "generated_answer": None if restricted else result.generated_answer,
        "retrieval_score": result.retrieval_score,
        "faithfulness_score": result.faithfulness_score,
        "citation_accuracy_score": result.citation_accuracy_score,
        "answer_relevance_score": result.answer_relevance_score,
        "latency_ms": result.latency_ms,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
        "cost_usd": float(result.cost_usd) if result.cost_usd is not None else None,
        "judge_model": result.judge_model,
        "judge_prompt_version": result.judge_prompt_version,
        "judge_error_code": result.judge_error_code,
        "details": details,
    }
    return body, restricted


def _cursor(value: str | None) -> repo.Slot | None:
    if value is None:
        return None
    try:
        target, question_id, trial = value.split(":")
        return int(target), UUID(question_id), int(trial)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Invalid cursor"
        ) from exc


def _comparison_error(exc: Exception) -> HTTPException:
    if isinstance(exc, run_comparison.ComparisonNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get("/{evaluation_run_id}/items", response_model=RunItemListResponse)
async def list_evaluation_run_items(
    request: Request,
    evaluation_run_id: str,
    principal: ViewPrincipal,
    db_session: DbSession,
    item_status: Annotated[EvaluationRunItemStatus | None, Query(alias="status")] = None,
    target: Annotated[int | None, Query(ge=0)] = None,
    tag: Annotated[str | None, Query(min_length=1, max_length=64)] = None,
    changed: Annotated[Literal["any", "regressed", "fixed"] | None, Query()] = None,
    reference_run_id: Annotated[str | None, Query(max_length=64)] = None,
    cursor: Annotated[str | None, Query(max_length=128)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> RunItemListResponse:
    run = await load_run(db_session, principal, evaluation_run_id)
    organization_id = organization_of(principal)
    question_ids: set[UUID] | None = None
    if tag is not None:
        question_ids = await repo.question_ids_with_tag(
            db_session, evaluation_set_id=run.evaluation_set_id, tag=tag.strip()
        )
    if changed is not None:
        # The plain list is a lookup; this filter computes a comparison of two runs.
        await enforce_rate_limit(RateLimitScope.evaluation_read)(request, principal)
        # Changes are per target; without one the first target is compared.
        target = target or 0
        try:
            changes = await run_comparison.changed_question_ids(
                db_session,
                organization_id=organization_id,
                run_id=run.id,
                reference_run_id=(
                    parse_id(reference_run_id, "Reference run") if reference_run_id else None
                ),
                target_index=target,
                change=None if changed == "any" else changed,
            )
        except (
            run_comparison.ComparisonNotFoundError,
            run_comparison.ComparisonInvalidError,
        ) as exc:
            raise _comparison_error(exc) from exc
        question_ids = set(changes) if question_ids is None else question_ids & set(changes)
    rows = await repo.list_items(
        db_session,
        organization_id=organization_id,
        run_id=run.id,
        limit=limit,
        after=_cursor(cursor),
        status=item_status.value if item_status else None,
        target_index=target,
        question_ids=sorted(question_ids, key=str) if question_ids is not None else None,
    )
    page = rows[:limit]
    access = await SourceAccess.load(
        db_session,
        principal=principal,
        organization_id=organization_id,
        details=[result.details for _, _, result in page if result is not None],
    )
    reviews = await repo.reviews_of(
        db_session, organization_id=organization_id, item_ids=[item.id for item, _, _ in page]
    )
    out = []
    for item, question, result in page:
        body, restricted = _result_body(result, access) if result is not None else (None, False)
        out.append(
            RunItemResponse(
                item_id=str(item.id),
                evaluation_question_id=str(item.evaluation_question_id),
                question=question,
                target_index=item.target_index,
                trial=item.trial,
                status=item.status,
                attempt=item.attempt,
                error_code=item.error_code,
                duration_ms=item.duration_ms,
                started_at=item.started_at,
                completed_at=item.completed_at,
                answer_restricted=restricted,
                result=RunItemResult(**body) if body is not None else None,
                reviews=[
                    RunItemReview(
                        metric=r.metric,
                        judge_score=r.judge_score,
                        override_score=r.override_score,
                        # A reason can quote the answer.
                        reason="" if restricted else r.reason,
                        reviewer_id=str(r.reviewer_id) if r.reviewer_id else None,
                        updated_at=r.updated_at,
                    )
                    for r in reviews.get(item.id, [])
                ],
            )
        )
    last = page[-1][0] if len(rows) > limit else None
    return RunItemListResponse(
        items=out,
        next_cursor=(
            f"{last.target_index}:{last.evaluation_question_id}:{last.trial}" if last else None
        ),
    )


async def _export_rows(
    factory: async_sessionmaker[AsyncSession],
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    run_id: UUID,
) -> AsyncIterator[list[dict[str, Any]]]:
    """Batches of export rows; one short session and one access check per batch."""
    after: UUID | None = None
    while True:
        with tenant_context_scope(organization_id):
            async with factory() as session:
                page = await repo.export_page(
                    session,
                    organization_id=organization_id,
                    run_id=run_id,
                    after_id=after,
                    limit=_EXPORT_BATCH,
                )
                access = await SourceAccess.load(
                    session,
                    principal=principal,
                    organization_id=organization_id,
                    details=[result.details for result, _, _ in page],
                )
                rows = []
                for result, question, item in page:
                    body, restricted = _result_body(result, access)
                    rows.append(
                        {
                            "item_id": str(item.id) if item else None,
                            "evaluation_question_id": str(result.evaluation_question_id),
                            "question": question,
                            "target_index": result.target_index,
                            "trial": result.trial,
                            "status": item.status if item else body["details"].get("status"),
                            "error_code": item.error_code if item else None,
                            "answer_restricted": restricted,
                            **body,
                        }
                    )
                after = page[-1][0].id if page else None
        if rows:
            yield rows
        if len(rows) < _EXPORT_BATCH:
            return


async def _as_json(batches: AsyncIterator[list[dict[str, Any]]]) -> AsyncIterator[str]:
    first = True
    yield "["
    async for rows in batches:
        for row in rows:
            yield ("" if first else ",") + json.dumps(row, default=str)
            first = False
    yield "]"


def _csv_line(values: list[Any]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow([csv_safe(value) for value in values])
    return buffer.getvalue()


async def _as_csv(batches: AsyncIterator[list[dict[str, Any]]]) -> AsyncIterator[str]:
    yield _csv_line(list(_CSV_COLUMNS))
    async for rows in batches:
        yield "".join(_csv_line([row.get(column) for column in _CSV_COLUMNS]) for row in rows)


@router.get("/{evaluation_run_id}/export", response_class=StreamingResponse)
async def export_evaluation_run(
    evaluation_run_id: str,
    request: Request,
    principal: ViewPrincipal,
    _: EvaluationLimit,
    db_session: DbSession,
    export_format: Annotated[Literal["csv", "json"], Query(alias="format")] = "csv",
) -> StreamingResponse:
    run: EvaluationRun = await load_run(db_session, principal, evaluation_run_id)
    organization_id, run_id = organization_of(principal), run.id
    await audit_log_service.record(
        db_session,
        organization_id=organization_id,
        user_id=actor_user_of(principal),
        action="evaluation.run.exported",
        resource_type="evaluation_run",
        resource_id=run_id,
        request_id=request_id_of(request),
        metadata={"format": export_format},
    )
    await db_session.commit()
    # The request session closes before the body is sent: the stream opens its own.
    factory = async_sessionmaker(bind=db_session.bind, expire_on_commit=False)
    batches = _export_rows(factory, principal, organization_id, run_id)
    body = _as_csv(batches) if export_format == "csv" else _as_json(batches)
    return StreamingResponse(
        body,
        media_type="text/csv" if export_format == "csv" else "application/json",
        headers={
            "Content-Disposition": f"attachment; filename=evaluation-{run_id}.{export_format}",
            "Cache-Control": "no-store",
        },
    )


@router.get("/{evaluation_run_id}/comparison")
async def get_evaluation_run_comparison(
    evaluation_run_id: str,
    principal: ViewPrincipal,
    db_session: DbSession,
    _: EvaluationReadLimit,
    reference_run_id: Annotated[str | None, Query(max_length=64)] = None,
    target_index: Annotated[int, Query(ge=0)] = 0,
) -> dict[str, Any]:
    """Metrics only (no document text): against the given or the pinned reference run."""
    run = await load_run(db_session, principal, evaluation_run_id)
    try:
        return await run_comparison.compare_runs(
            db_session,
            organization_id=organization_of(principal),
            run_id=run.id,
            reference_run_id=(
                parse_id(reference_run_id, "Reference run") if reference_run_id else None
            ),
            target_index=target_index,
        )
    except (run_comparison.ComparisonNotFoundError, run_comparison.ComparisonInvalidError) as exc:
        raise _comparison_error(exc) from exc


@router.get("/{evaluation_run_id}/comparison/items", response_model=ComparisonItemListResponse)
async def list_evaluation_run_changes(
    evaluation_run_id: str,
    principal: ViewPrincipal,
    db_session: DbSession,
    _: EvaluationReadLimit,
    reference_run_id: Annotated[str | None, Query(max_length=64)] = None,
    target_index: Annotated[int, Query(ge=0)] = 0,
    after_question_id: Annotated[str | None, Query(max_length=64)] = None,
    change: Annotated[Literal["regressed", "fixed"] | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ComparisonItemListResponse:
    run = await load_run(db_session, principal, evaluation_run_id)
    organization_id = organization_of(principal)
    try:
        page = await run_comparison.changed_items(
            db_session,
            organization_id=organization_id,
            run_id=run.id,
            reference_run_id=(
                parse_id(reference_run_id, "Reference run") if reference_run_id else None
            ),
            target_index=target_index,
            after_question_id=(
                parse_id(after_question_id, "Question") if after_question_id else None
            ),
            change=change,
            limit=limit,
        )
    except (run_comparison.ComparisonNotFoundError, run_comparison.ComparisonInvalidError) as exc:
        raise _comparison_error(exc) from exc
    item_ids = [
        UUID(entry[key])
        for entry in page["items"]
        for key in ("reference_item_id", "candidate_item_id")
        if entry[key] != "None"
    ]
    rows = await db_session.execute(
        select(EvaluationResult.run_item_id, EvaluationResult.details).where(
            EvaluationResult.organization_id == organization_id,
            EvaluationResult.run_item_id.in_(item_ids),
        )
    )
    details = {str(item_id): value for item_id, value in rows.all()}
    access = await SourceAccess.load(
        db_session,
        principal=principal,
        organization_id=organization_id,
        details=list(details.values()),
    )
    items = []
    for entry in page["items"]:
        for side in ("reference", "candidate"):
            restricted = access.answer_restricted(details.get(entry[f"{side}_item_id"]))
            entry[f"{side}_answer_restricted"] = restricted
            if restricted:
                entry[f"{side}_answer"] = None
        items.append(ComparisonItem(**entry))
    return ComparisonItemListResponse(
        items=items, next_after_question_id=page["next_after_question_id"]
    )
