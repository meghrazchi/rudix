"""Audience views of an import validation report (R17-06, decision D11).

The job stores the full report. The CLI is for instance operators and shows all of it. The owner
API is not trusted with facts about other tenants of the instance: the plan of an archive with
attacker-chosen emails, ids, slugs and domains would otherwise be an oracle for "does this exist
on the instance". Every consumer that returns a report to a caller must go through
``report_view``; an unknown audience gets the restricted (owner) view.
"""

from __future__ import annotations

from typing import Final, Literal

from app.domains.portability.services.import_.schemas import (
    FollowUp,
    IdentityPlan,
    ImportValidationReport,
)

Audience = Literal["operator", "owner"]
OPERATOR: Final[Audience] = "operator"
OWNER: Final[Audience] = "owner"


def report_view(report: ImportValidationReport, audience: str = OWNER) -> ImportValidationReport:
    """The report as ``audience`` may see it; the argument is never modified."""
    if audience == OPERATOR:
        return report
    view = report.model_copy(deep=True)
    plan = view.plan
    if plan is None:
        return view
    users = plan.identity.users_in_archive
    plan.identity = IdentityPlan(users_in_archive=users)  # no matched/new split, no addresses
    plan.id_collisions = {}  # only ``id_mode`` remains
    plan.organization.domain_conflicts = []  # the count stays
    for table in plan.tables:
        if table.table == "users":
            table.to_create = table.rows_in_archive
            table.skipped = 0
    plan.follow_ups = [_follow_up(f, users) for f in plan.follow_ups]
    return view


def _follow_up(follow_up: FollowUp, users: int) -> FollowUp:
    if follow_up.code != "set_passwords":
        return follow_up
    return follow_up.model_copy(update={"count": users})
