"""Usage events of the model calls of an evaluation (R18-08).

One event per (operation, provider, model, task, key source, outcome) of one unit of work,
tagged ``evaluation`` with the run id. The caller writes them in the transaction that makes
the unit of work durable, so a redelivery never books it twice. Counts and ids only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.repositories.usage import UsageRepository
from app.domains.evaluations.services.evaluation_usage import EVALUATION_MODEL_CALL_EVENT


def call_totals(calls: Sequence[Any]) -> tuple[int, int, Decimal]:
    """Input tokens, output tokens and cost of the traced calls (unpriced calls cost 0)."""
    return (
        sum(call.input_tokens for call in calls),
        sum(call.output_tokens for call in calls),
        sum((call.cost_usd or Decimal(0) for call in calls), Decimal(0)),
    )


async def record_model_usage(
    session: AsyncSession,
    repository: UsageRepository,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    calls: Sequence[Any],
    metadata: Mapping[str, str],
    request_id: str | None = None,
) -> int:
    groups: dict[tuple[str, str, str, str, str, str | None], list[Any]] = {}
    for call in calls:
        key = (
            call.operation,
            call.provider,
            call.model,
            call.task_type,
            call.credential_source,
            call.error_code,
        )
        groups.setdefault(key, []).append(call)
    for (operation, provider, model, task, source, error), members in groups.items():
        input_tokens, output_tokens, cost = call_totals(members)
        priced = any(member.cost_usd is not None for member in members)
        await repository.create_usage_event(
            session,
            organization_id=organization_id,
            user_id=user_id,
            event_type=EVALUATION_MODEL_CALL_EVENT,
            model_name=model[:128],
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost if priced else None,
            metadata={**metadata, "calls": len(members), "operation": operation},
            provider_key=provider[:64],
            task_type=task[:64],
            error_code=error,
            request_id=request_id,
            credential_source=source if source in ("organization", "platform") else None,
            cached_input_tokens=sum(member.cached_input_tokens for member in members),
        )
    return len(groups)
