"""Checks of the archive against the target database, run after the walk (R17-06).

All reads, never writes. Cross-tenant lookups see only what an operator session may see and
report booleans and counts, never rows of other organizations.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import _SETTINGS_ATTR as KNOWN_FLAGS
from app.domains.portability.services.import_.schemas import (
    IdentityEntry,
    IdentityPlan,
    OrganizationPlan,
    SkippedRows,
)
from app.domains.portability.services.import_.sinks import Facts, Issues
from app.models.connector import ConnectorProvider
from app.models.org_domain_verification import OrgDomainVerification
from app.models.organization import Organization
from app.models.permissions import PermissionType
from app.models.user import User

_IN_BATCH = 500


def _chunks(values: list[Any]) -> list[list[Any]]:
    return [values[i : i + _IN_BATCH] for i in range(0, len(values), _IN_BATCH)]


async def check_organization(
    session: AsyncSession, facts: Facts, issues: Issues
) -> OrganizationPlan:
    plan = OrganizationPlan(name=facts.org_name, slug=facts.org_slug)
    if facts.org_slug:
        taken = (
            await session.execute(
                select(Organization.id).where(Organization.slug == facts.org_slug)
            )
        ).first()
        if taken is not None:
            plan.slug_conflict = True
            plan.suggested_slug = f"{facts.org_slug[:240]}-{uuid4().hex[:6]}"
            issues.add(
                "warning",
                "slug_conflict",
                "The organization slug is taken on the target; a new slug is used.",
            )
    plan.domains = sorted(facts.domains)
    for batch in _chunks(plan.domains):
        rows = await session.execute(
            select(OrgDomainVerification.domain).where(
                OrgDomainVerification.domain.in_(batch),
                OrgDomainVerification.status == "verified",
            )
        )
        plan.domain_conflicts.extend(sorted({r[0] for r in rows}))
    plan.domain_conflict_count = len(plan.domain_conflicts)
    if plan.domain_conflicts:
        issues.add(
            "warning",
            "domain_conflict",
            "Some domains are already verified by another organization on the target.",
            count=len(plan.domain_conflicts),
        )
    return plan


async def check_identity(session: AsyncSession, facts: Facts, issues: Issues) -> IdentityPlan:
    plan = IdentityPlan(users_in_archive=len(facts.users))
    matched: set[str] = set()
    conflicts = 0
    for batch in _chunks(facts.users):
        emails = [email for _, email in batch]
        ids = [uid for uid, _ in batch if uid is not None]
        lowered = func.lower(User.email)
        rows = (
            await session.execute(
                select(User.id, lowered).where((lowered.in_(emails)) | (User.id.in_(ids)))
            )
        ).all()
        by_email = {email for _, email in rows}
        by_id = {uid: email for uid, email in rows}
        matched |= by_email & set(emails)
        conflicts += sum(1 for uid, email in batch if uid in by_id and by_id[uid] != email)
    plan.matched = len(matched)
    plan.to_create = len({email for _, email in facts.users} - matched)
    plan.id_conflicts = conflicts
    cap = settings.portability_plan_sample_size
    ordered = sorted({email for _, email in facts.users})
    plan.sample = [
        IdentityEntry(email=e, status="matched" if e in matched else "to_create")
        for e in ordered[:cap]
    ]
    plan.sample_truncated = len(ordered) > cap
    return plan


async def check_references(
    session: AsyncSession, facts: Facts, issues: Issues
) -> list[SkippedRows]:
    """Values the target must know: connector providers (error), permissions and flags (skip)."""
    skipped: list[SkippedRows] = []
    provider_ids = [p for p in facts.provider_ids if p is not None]
    existing: set[Any] = set()
    for batch in _chunks(provider_ids):
        rows = await session.execute(
            select(ConnectorProvider.id).where(ConnectorProvider.id.in_(batch))
        )
        existing |= {r[0] for r in rows}
    missing = sum(n for p, n in facts.provider_ids.items() if p is not None and p not in existing)
    if missing:
        issues.add(
            "error",
            "connector_provider_missing",
            "Connections use a connector provider that does not exist on the target.",
            table="connector_connections",
            count=missing,
        )
    known_permissions = {p.value for p in PermissionType}
    for table, counter, known, code, label in (
        (
            "custom_role_permissions",
            facts.permissions,
            known_permissions,
            "unknown_permission",
            "permissions",
        ),
        ("org_feature_flag_overrides", facts.flags, set(KNOWN_FLAGS), "unknown_flag", "flags"),
    ):
        count = sum(n for value, n in counter.items() if value not in known)
        if count:
            skipped.append(SkippedRows(table=table, reason=code, count=count))
            issues.add(
                "warning",
                code,
                f"Rows with {label} this release does not know are skipped.",
                table=table,
                count=count,
            )
    return skipped
