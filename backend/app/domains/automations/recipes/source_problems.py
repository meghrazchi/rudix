"""A5: tell admins when a source stops working (AU-06). No model.

A problem is told once until it is solved. Texts of providers are never copied: the result
holds a code from the list below.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from pydantic import model_validator
from sqlalchemy import func, select

from app.domains.automations.recipes.base import (
    Outcome,
    Part,
    Recipe,
    RecipeSettings,
    RunContext,
)
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.owner import ADMIN_ROLES
from app.domains.automations.services.places import check_place
from app.domains.automations.services.times import aware
from app.models.automation_result import AutomationPartType
from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncRun
from app.models.enums import ConnectorConnectionStatus, ConnectorSyncRunStatus

VERSION = 1
_ENDED = (ConnectorSyncRunStatus.completed.value, ConnectorSyncRunStatus.failed.value)
# Codes of the sync engine and what they mean for a person; all others are "sync_failed".
_CODES = {
    "auth_error": "sign_in_needed",
    "permission_error": "permission_missing",
    "permission_denied": "permission_missing",
    "setup_incomplete": "setup_incomplete",
    "rate_limit": "too_many_requests",
}
# Usually over by itself; told when it lasts.
_PASSING = {"too_many_requests": timedelta(hours=24)}


class SourceProblemsSettings(RecipeSettings):
    @model_validator(mode="after")
    def _connections_only(self) -> SourceProblemsSettings:
        if self.scope.mode not in ("all", "connections"):
            raise ValueError("choose connections or all sources")
        return self


@dataclass(frozen=True)
class Problem:
    connection_id: UUID
    name: str
    code: str
    since: datetime


def _code(run: ConnectorSyncRun | None, status: str) -> str | None:
    if run is not None and run.status == ConnectorSyncRunStatus.failed.value:
        return _CODES.get(str((run.error_details_json or {}).get("code") or ""), "sync_failed")
    return "connection_error" if status == ConnectorConnectionStatus.error.value else None


async def find_problems(ctx: RunContext) -> tuple[int, list[Problem]]:
    """Connections looked at, and those whose last finished sync failed or that report an
    error. A connection somebody turned off is not a problem."""
    place = ctx.settings.scope
    connections = select(ConnectorConnection).where(
        ConnectorConnection.organization_id == ctx.organization_id,
        ConnectorConnection.status.in_(
            (ConnectorConnectionStatus.active.value, ConnectorConnectionStatus.error.value)
        ),
    )
    if place.mode == "connections":
        connections = connections.where(ConnectorConnection.id.in_(place.connection_ids))
    newest = (
        select(
            ConnectorSyncRun.id,
            func.row_number()
            .over(
                partition_by=ConnectorSyncRun.connection_id,
                order_by=(ConnectorSyncRun.completed_at.desc(), ConnectorSyncRun.id),
            )
            .label("place"),
        )
        .where(
            ConnectorSyncRun.organization_id == ctx.organization_id,
            ConnectorSyncRun.status.in_(_ENDED),
            ConnectorSyncRun.completed_at.is_not(None),
        )
        .subquery()
    )
    async with ctx.sessions() as session:
        await check_place(session, organization_id=ctx.organization_id, place=place)
        rows = list(
            (await session.execute(connections.order_by(ConnectorConnection.display_name)))
            .scalars()
            .all()
        )
        runs = await session.execute(
            select(ConnectorSyncRun)
            .join(newest, newest.c.id == ConnectorSyncRun.id)
            .where(newest.c.place == 1)
        )
        last = {run.connection_id: run for run in runs.scalars().all()}
        # The first failure after the last success.
        succeeded = (
            select(
                ConnectorSyncRun.connection_id,
                func.max(ConnectorSyncRun.completed_at).label("at"),
            )
            .where(
                ConnectorSyncRun.organization_id == ctx.organization_id,
                ConnectorSyncRun.status == ConnectorSyncRunStatus.completed.value,
            )
            .group_by(ConnectorSyncRun.connection_id)
            .subquery()
        )
        begun = await session.execute(
            select(ConnectorSyncRun.connection_id, func.min(ConnectorSyncRun.completed_at))
            .outerjoin(succeeded, succeeded.c.connection_id == ConnectorSyncRun.connection_id)
            .where(
                ConnectorSyncRun.organization_id == ctx.organization_id,
                ConnectorSyncRun.status == ConnectorSyncRunStatus.failed.value,
                succeeded.c.at.is_(None) | (ConnectorSyncRun.completed_at > succeeded.c.at),
            )
            .group_by(ConnectorSyncRun.connection_id)
        )
        since = {row[0]: row[1] for row in begun.all() if row[1] is not None}
    problems = []
    for connection in rows:
        code = _code(last.get(connection.id), connection.status)
        if code is None:
            continue
        begin = aware(since.get(connection.id) or connection.updated_at)
        if ctx.now - begin >= _PASSING.get(code, timedelta(0)):
            problems.append(Problem(connection.id, connection.display_name, code, begin))
    return len(rows), problems


async def run(ctx: RunContext) -> Outcome:
    checked, problems = await find_problems(ctx)
    before = dict(ctx.memory.get("told") or {})
    fresh = [p for p in problems if before.get(str(p.connection_id)) != p.code]
    return Outcome(
        news=bool(fresh),
        parts=tuple(
            Part(
                type=AutomationPartType.table,
                content={
                    "group": "source_problems",
                    "connection_id": str(problem.connection_id),
                    "name": problem.name,
                    "problem": problem.code,
                    "since": problem.since.isoformat(),
                    "is_new": problem in fresh,
                },
            )
            for problem in problems
        ),
        counts={"problems": len(problems), "new": len(fresh)},
        documents_checked=checked,
        memory={"told": {str(p.connection_id): p.code for p in problems}},
    )


SOURCE_PROBLEMS = Recipe(
    key="source_problems",
    version=VERSION,
    settings_model=SourceProblemsSettings,
    schedules=("on_change", "daily", "weekdays", "weekly", "manual"),
    default_schedule=Schedule(kind="on_change", at_most="daily"),
    run=run,
    uses_model=False,
    roles=ADMIN_ROLES,
    wake_on=frozenset({"sources"}),
    catch_up=True,
)
