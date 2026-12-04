"""The principal an evaluation run asks its questions as (1.2.0, R12-11).

The chat-pipeline path authorises every question like a chat request, so the run needs a
principal of the evaluation set's organisation:

- a run started by a user: that user, with the current membership role, which must still
  be ``owner`` or ``admin`` (the roles that may start a run); a user who left the
  organisation, was deactivated, or lost the role fails the run (no question is asked);
- a run started without a user (a service account or API key with ``evaluations:run``): a
  synthetic ``admin`` principal of the organisation (``auth_provider="evaluation"``, its
  user id is the run id, never a ``users`` row). It sees what an administrator sees, as
  the legacy path, which searches the whole organisation, did; nothing outside the
  organisation. Its usage event names no user.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.workers.base_task import PermanentTaskError

EVALUATION_AUTH_PROVIDER = "evaluation"
RUN_ROLES = frozenset({OrganizationRole.owner.value, OrganizationRole.admin.value})


@dataclass(frozen=True)
class EvaluationPrincipal:
    principal: AuthenticatedPrincipal
    # The ``users.id`` usage events name; ``None`` for the synthetic principal.
    usage_user_id: UUID | None


def _parse_user_id(user_id: str | None) -> UUID | None:
    if user_id is None:
        return None
    try:
        return UUID(user_id)
    except ValueError:
        return None


async def resolve_evaluation_principal(
    session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: str | None,
    evaluation_run_id: UUID,
) -> EvaluationPrincipal:
    parsed_user_id = _parse_user_id(user_id)
    if parsed_user_id is None:
        return EvaluationPrincipal(
            principal=AuthenticatedPrincipal(
                user_id=str(evaluation_run_id),
                organization_id=str(organization_id),
                roles=[OrganizationRole.admin.value],
                auth_provider=EVALUATION_AUTH_PROVIDER,
            ),
            usage_user_id=None,
        )
    row = (
        await session.execute(
            select(User.is_active, User.email, OrganizationMember.role)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                User.id == parsed_user_id,
                OrganizationMember.organization_id == organization_id,
            )
        )
    ).one_or_none()
    role = str(row.role or "").strip().lower() if row is not None else ""
    if row is None or not row.is_active or role not in RUN_ROLES:
        raise PermanentTaskError("Evaluation principal is no longer allowed to run evaluations")
    return EvaluationPrincipal(
        principal=AuthenticatedPrincipal(
            user_id=str(parsed_user_id),
            organization_id=str(organization_id),
            email=row.email,
            roles=[role],
            auth_provider=EVALUATION_AUTH_PROVIDER,
        ),
        usage_user_id=parsed_user_id,
    )
