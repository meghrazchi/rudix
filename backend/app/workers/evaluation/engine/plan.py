"""Plan step: pin the dataset, create the run items (R18-02).

Idempotent: a second delivery of the plan creates no item twice (unique slot per run, target,
question, trial) and rewrites the same counters.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.evaluations.executors.registry import run_executor_name
from app.domains.evaluations.question_rules import effective_sources, legacy_source
from app.domains.evaluations.repositories.run_control import RunControlRepository, engine_state_of
from app.domains.evaluations.repositories.run_items import ItemSpec, RunItemRepository
from app.domains.evaluations.services.dataset_health import (
    failing_code,
    load_reference_documents,
    reference_of,
    validate_questions,
)
from app.domains.evaluations.services.run_estimate import estimate_run
from app.models.evaluation import EvaluationQuestion
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.engine.errors import ERROR_TOO_MANY_ITEMS
from app.workers.evaluation.engine.identity import build_run_fingerprint
from app.workers.evaluation.principal import resolve_evaluation_principal
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_items = RunItemRepository()
logger = get_logger("evaluation.plan")


class RunRejectedError(Exception):
    """The run cannot start; ``code`` is the safe error code stored on the failed run."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code


class RunTooLargeError(RunRejectedError):
    """The run would exceed ``EVALUATION_MAX_ITEMS_PER_RUN``."""

    def __init__(self, detail: str = "") -> None:
        super().__init__(ERROR_TOO_MANY_ITEMS, detail)


def question_hash(question: EvaluationQuestion) -> str:
    """SHA-256 of what the question said when the run was planned.

    The R18-04 rule fields join the hash only when they carry a value, so the hash of a
    question that uses none of them is the one earlier releases computed."""
    payload: dict[str, Any] = {
        "question": question.question,
        "expected_answer": question.expected_answer,
        "expected_document_id": (
            str(question.expected_document_id) if question.expected_document_id else None
        ),
        "expected_page_number": question.expected_page_number,
    }
    payload.update(rule_hash_fields(question))
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def rule_hash_fields(question: EvaluationQuestion) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    sources = [source.to_json() for source in effective_sources(question)]
    legacy = legacy_source(question)
    if sources and sources != ([legacy.to_json()] if legacy is not None else []):
        fields["expected_sources"] = sources
    for name in ("expected_behavior", "required_facts", "forbidden_content", "weight", "split"):
        value = getattr(question, name)
        if value is not None:
            fields[name] = value
    return fields


REJECT_PRINCIPAL = "launcher_not_allowed"


@dataclass(frozen=True)
class PlanResult:
    items_total: int
    created: int
    already_planned: bool
    reference_missing: int = 0


async def _check_dataset(session: Any, ctx: RunContext) -> tuple[frozenset[UUID], dict[str, int]]:
    """Validate the pinned dataset (R18-04). Raises ``RunRejectedError`` for a dataset that
    makes the run meaningless; returns the questions with a missing or stale reference (an
    item outcome, not a failure) and the issue counts for the run state."""
    pinned = ctx.pinned
    if pinned is None:
        return frozenset(), {}
    if pinned.rejection is not None:
        raise RunRejectedError(pinned.rejection)
    org = ctx.owner_organization_id
    principal = ctx.pipeline_principal
    if principal is None:
        # The single task path searches the whole organization and has no principal of its
        # own. The documents are checked as the launching user; a launcher who is no longer
        # an active owner or admin of the organization fails the run with a safe code.
        try:
            principal = await resolve_evaluation_principal(
                session,
                organization_id=org,
                user_id=ctx.user_id,
                evaluation_run_id=ctx.parsed_run_id,
            )
        except PermanentTaskError as exc:
            raise RunRejectedError(REJECT_PRINCIPAL) from exc
    issues = await validate_questions(
        session,
        organization_id=org,
        questions=ctx.questions,
        principal=principal.principal,
    )
    code = failing_code(issues)
    if code is not None:
        raise RunRejectedError(code)
    documents = await load_reference_documents(session, ctx.questions)
    missing = frozenset(
        question.id
        for question in ctx.questions
        if reference_of(question, documents, org).run_outcome is not None
    )
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue["issue_type"]] = counts.get(issue["issue_type"], 0) + 1
    return missing, counts


async def plan_run(ctx: RunContext, targets: list[ChunkingComparisonTarget]) -> PlanResult:
    f = facade()
    org = ctx.owner_organization_id
    target_count = max(1, len(targets))
    trials = ctx.run_config.trials
    total = len(ctx.questions) * target_count * trials
    async with f.SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=ctx.parsed_run_id)
        if run is None:
            raise PermanentTaskError(f"Evaluation run not found: {ctx.evaluation_run_id}")
        state = engine_state_of(run)
        if state.get("planned") is True:
            stored = (state.get("pinned") or {}).get("reference_missing") or []
            ctx.reference_missing_ids = frozenset(UUID(value) for value in stored)
            return PlanResult(
                items_total=run.items_total,
                created=0,
                already_planned=True,
                reference_missing=len(stored),
            )
        missing, issue_counts = await _check_dataset(session, ctx)
        ctx.reference_missing_ids = missing
        if total > settings.evaluation_max_items_per_run:
            raise RunTooLargeError(f"{total} items exceed the limit")
        pinned = ctx.pinned
        if pinned is None:
            latest = await f._evaluation_repository.get_dataset_version(
                session, evaluation_set_id=run.evaluation_set_id
            )
            version_id = latest.id if latest is not None else None
            version_number = latest.version_number if latest is not None else None
            matches = latest.question_count == len(ctx.questions) if latest is not None else None
            dataset_state: dict[str, Any] = {}
        else:
            version_id, version_number = pinned.version_id, pinned.version_number
            matches = True if pinned.version_id is not None else None
            dataset_state = {
                **pinned.state(),
                "reference_missing": sorted(str(question_id) for question_id in missing),
                "validation": issue_counts,
            }
        specs = [
            ItemSpec(
                question_id=q.id, question_hash=question_hash(q), target_index=index, trial=trial
            )
            for index in range(target_count)
            for trial in range(trials)
            for q in ctx.questions
        ]
        try:
            async with session.begin_nested():
                created = await _items.create_missing(
                    session, organization_id=org, run_id=ctx.parsed_run_id, specs=specs
                )
        except IntegrityError:
            # Another delivery planned at the same moment: its items are the plan.
            created = 0
        estimate = await _estimate(session, ctx, run.evaluation_set_id, total)
        fingerprint = build_run_fingerprint(ctx, targets, dataset_version=version_number)
        await _control.set_identity(
            session,
            organization_id=org,
            run_id=ctx.parsed_run_id,
            executor=run_executor_name(ctx),
            fingerprint=fingerprint.to_json(),
            config_hash=fingerprint.digest(),
            dataset_version_id=version_id,
        )
        await _control.write_progress(
            session,
            organization_id=org,
            run_id=ctx.parsed_run_id,
            items_total=total,
            items_done=0,
            items_errored=0,
            usage=(0, 0, Decimal(0)),
        )
        await _control.merge_config(
            session,
            organization_id=org,
            run_id=ctx.parsed_run_id,
            patch=_dataset_config_patch(ctx),
            state_patch={
                "planned": True,
                # Who started the run: every later slice and a recovery re-enqueue run as
                # this user, never as a fallback principal.
                "user_id": ctx.user_id,
                "request_id": ctx.request_id,
                "document_ids": [str(document_id) for document_id in ctx.document_ids],
                "pinned": {
                    **dataset_state,
                    "dataset_version_id": str(version_id) if version_id is not None else None,
                    "dataset_version_number": version_number,
                    # Without a published version the questions of the set at plan time are
                    # what the run measures; the item hashes record their text.
                    "question_count": len(ctx.questions),
                    "matches_version": matches,
                },
                "trials": trials,
                "estimate": estimate,
                "unenforced_cost_limit": _cost_limit_unenforced(ctx, estimate),
                "targets": {},
                # R18-06: one judge for the whole run, whatever the profiles say later.
                "judge": ctx.judge.to_state() if ctx.judge else None,
            },
        )
        await session.commit()
    return PlanResult(
        items_total=total, created=created, already_planned=False, reference_missing=len(missing)
    )


async def _estimate(session: Any, ctx: RunContext, set_id: UUID, items: int) -> dict[str, Any]:
    profile = ctx.resolved_profile
    answer = (
        (profile.provider_type, profile.base_model)
        if profile is not None
        else ("openai", ctx.run_config.model_name)
    )
    judge = (ctx.judge.provider, ctx.judge.model) if ctx.judge else None
    return await estimate_run(
        session,
        organization_id=ctx.owner_organization_id,
        evaluation_set_id=set_id,
        items=items,
        answer_model=answer,
        judge_model=judge,
        judge_correctness=ctx.run_config.judge_correctness,
    )


def _cost_limit_unenforced(ctx: RunContext, estimate: dict[str, Any]) -> bool:
    """A cost limit that can never trigger is said out loud, not silently ignored."""
    limits = (settings.evaluation_max_run_cost_usd, ctx.run_config.max_cost_usd)
    if not estimate.get("unpriced") or all(limit is None for limit in limits):
        return False
    logger.warning(
        "evaluation.run.cost_limit_unenforced",
        organization_id=str(ctx.owner_organization_id),
        run_id=str(ctx.parsed_run_id),
        reason="unpriced_model",
    )
    return True


def _dataset_config_patch(ctx: RunContext) -> dict[str, Any]:
    """Top-level markers a gate reads without opening the engine state (R18-04)."""
    pinned = ctx.pinned
    if pinned is None:
        return {}
    return {"dataset_draft": pinned.draft, "dataset_split": pinned.split}
