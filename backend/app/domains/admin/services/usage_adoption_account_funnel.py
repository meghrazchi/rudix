"""Account funnel for the usage and adoption report (0.9.0, A1, extends F353).

Steps: invited -> accepted the invitation -> verified the email address -> first sign-in.
Like the activation funnel, it is cohort-based: the caller passes the user ids of the cohort
(members who joined in the selected window, after the role filter), and each step counts how
many of them ever reached it. Steps are returned with ``group="account"``; drop-off is
computed within the group. Reads existing rows only (invitations, ``users.email_verified_at``,
refresh sessions); no new persisted state.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.schemas.usage_adoption import ActivationFunnelStepResponse
from app.models.auth_session import AuthRefreshSession
from app.models.organization_invitation import OrganizationInvitation
from app.models.organization_member import OrganizationMember
from app.models.user import User

ACCOUNT_FUNNEL_STEPS: tuple[tuple[str, str], ...] = (
    ("invited", "Invited"),
    ("accepted_invitation", "Accepted the invitation"),
    ("verified_email", "Verified email address"),
    ("first_login", "Signed in for the first time"),
)


async def _ids(session: AsyncSession, statement: object) -> set[UUID]:
    result = await session.execute(statement)  # type: ignore[call-overload]
    return {row[0] for row in result.all() if isinstance(row[0], UUID)}


async def account_step_user_ids(
    session: AsyncSession, organization_id: UUID
) -> dict[str, set[UUID]]:
    invited = await _ids(
        session,
        select(User.id)
        .join(OrganizationInvitation, func.lower(OrganizationInvitation.email) == User.email)
        .where(OrganizationInvitation.organization_id == organization_id),
    )
    accepted = await _ids(
        session,
        select(OrganizationInvitation.accepted_by_user_id).where(
            OrganizationInvitation.organization_id == organization_id,
            OrganizationInvitation.status == "accepted",
            OrganizationInvitation.accepted_by_user_id.is_not(None),
        ),
    )
    # SSO- and SCIM-provisioned users count as verified (as at login), even without a
    # ``email_verified_at`` timestamp.
    verified = await _ids(
        session,
        select(User.id)
        .join(OrganizationMember, OrganizationMember.user_id == User.id)
        .where(
            OrganizationMember.organization_id == organization_id,
            or_(User.email_verified_at.is_not(None), User.provisioned_by != "manual"),
        ),
    )
    signed_in = await _ids(
        session,
        select(AuthRefreshSession.user_id)
        .where(AuthRefreshSession.organization_id == organization_id)
        .distinct(),
    )
    return {
        "invited": invited,
        "accepted_invitation": accepted,
        "verified_email": verified,
        "first_login": signed_in,
    }


def build_account_funnel(
    reached_by_step: dict[str, set[UUID]], cohort_ids: set[UUID]
) -> list[ActivationFunnelStepResponse]:
    steps: list[ActivationFunnelStepResponse] = []
    previous: int | None = None
    for key, label in ACCOUNT_FUNNEL_STEPS:
        reached = len(reached_by_step.get(key, set()) & cohort_ids)
        drop_off = None
        if previous is not None and previous > 0:
            drop_off = round((previous - reached) / previous, 4)
        steps.append(
            ActivationFunnelStepResponse(
                step=key,
                label=label,
                users_reached=reached,
                drop_off_rate=drop_off,
                group="account",
            )
        )
        previous = reached
    return steps


async def get_account_funnel(
    session: AsyncSession, *, organization_id: UUID, cohort_ids: set[UUID]
) -> list[ActivationFunnelStepResponse]:
    if not cohort_ids:
        return build_account_funnel({}, set())
    reached = await account_step_user_ids(session, organization_id)
    return build_account_funnel(reached, cohort_ids)
