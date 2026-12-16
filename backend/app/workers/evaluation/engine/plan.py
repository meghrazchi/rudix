"""Plan step: pin the dataset, create the run items (R18-02).

Idempotent: a second delivery of the plan creates no item twice (unique slot per run, target,
question, trial) and rewrites the same counters. The cost estimate is a count-based
placeholder until the estimator of R18-08.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.domains.evaluations.executors.registry import run_executor_name
from app.domains.evaluations.repositories.run_control import RunControlRepository, engine_state_of
from app.domains.evaluations.repositories.run_items import ItemSpec, RunItemRepository
from app.models.evaluation import EvaluationQuestion
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import ChunkingComparisonTarget
from app.workers.evaluation.engine.errors import ERROR_TOO_MANY_ITEMS
from app.workers.evaluation.engine.identity import build_run_fingerprint
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_items = RunItemRepository()


class RunTooLargeError(Exception):
    """The run would exceed ``EVALUATION_MAX_ITEMS_PER_RUN``."""

    code = ERROR_TOO_MANY_ITEMS


def question_hash(question: EvaluationQuestion) -> str:
    """SHA-256 of what the question said when the run was planned."""
    payload: dict[str, Any] = {
        "question": question.question,
        "expected_answer": question.expected_answer,
        "expected_document_id": (
            str(question.expected_document_id) if question.expected_document_id else None
        ),
        "expected_page_number": question.expected_page_number,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PlanResult:
    items_total: int
    created: int
    already_planned: bool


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
        if engine_state_of(run).get("planned") is True:
            return PlanResult(items_total=run.items_total, created=0, already_planned=True)
        if total > settings.evaluation_max_items_per_run:
            raise RunTooLargeError(f"{total} items exceed the limit")
        versions = await f._evaluation_repository.list_dataset_versions(
            session, evaluation_set_id=run.evaluation_set_id
        )
        pinned = versions[0] if versions else None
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
        fingerprint = build_run_fingerprint(
            ctx, targets, dataset_version=pinned.version_number if pinned is not None else None
        )
        await _control.set_identity(
            session,
            organization_id=org,
            run_id=ctx.parsed_run_id,
            executor=run_executor_name(ctx),
            fingerprint=fingerprint.to_json(),
            config_hash=fingerprint.digest(),
            dataset_version_id=pinned.id if pinned is not None else None,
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
            patch={},
            state_patch={
                "planned": True,
                # Who started the run: every later slice and a recovery re-enqueue run as
                # this user, never as a fallback principal.
                "user_id": ctx.user_id,
                "request_id": ctx.request_id,
                "document_ids": [str(document_id) for document_id in ctx.document_ids],
                "pinned": {
                    "dataset_version_id": str(pinned.id) if pinned is not None else None,
                    "dataset_version_number": (
                        pinned.version_number if pinned is not None else None
                    ),
                    # Without a published version the questions of the set at plan time are
                    # what the run measures; the item hashes record their text.
                    "question_count": len(ctx.questions),
                    "matches_version": (
                        pinned.question_count == len(ctx.questions) if pinned is not None else None
                    ),
                },
                "trials": trials,
                "estimate": {"basis": "item_count", "items": total},
                "targets": {},
            },
        )
        await session.commit()
    return PlanResult(items_total=total, created=created, already_planned=False)
