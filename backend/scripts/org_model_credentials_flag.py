"""Seed or clear the F159 ``org_model_credentials`` override per organization (R11-12).

The flag decides which organizations may bring their own model keys. It is operator-only:
the organization admin feature-flag API refuses to change it (``403``), so an owner or admin
cannot turn it on for their own organization. Runs on the maintenance session
(``DATABASE_MAINTENANCE_URL``, BYPASSRLS) so it reaches every organization. Idempotent;
reports counts only. Each change is written to the organization's audit log.

Usage (inside the API container):
    # Before FEATURE_ENABLE_ORG_MODEL_CREDENTIALS=true: keep every existing organization off.
    # Organizations that already have an override keep it.
    python scripts/org_model_credentials_flag.py seed --all-existing
    # Turn one organization on (or off again: --value false).
    python scripts/org_model_credentials_flag.py seed --organization-id <uuid> --value true
    # Remove overrides (the organization then inherits the environment switch).
    python scripts/org_model_credentials_flag.py clear --organization-id <uuid>
    python scripts/org_model_credentials_flag.py clear --all-existing
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.db.session import maintenance_session
from app.domains.admin import audit_events
from app.domains.admin.repositories.feature_flags import FeatureFlagRepository
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.models.organization import Organization

FLAG_NAME = "org_model_credentials"
REASON = "operator: scripts/org_model_credentials_flag.py"


@dataclass
class Counts:
    created: int = 0
    updated: int = 0
    cleared: int = 0
    unchanged: int = 0
    missing: int = 0

    def line(self) -> str:
        return (
            f"created={self.created} updated={self.updated} cleared={self.cleared} "
            f"unchanged={self.unchanged} missing={self.missing}"
        )


def _value(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered not in ("true", "false"):
        raise argparse.ArgumentTypeError("expected true or false")
    return lowered == "true"


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed or clear the org_model_credentials override per organization."
    )
    parser.add_argument("action", choices=("seed", "clear"))
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--organization-id", type=UUID, help="One organization")
    target.add_argument(
        "--all-existing",
        action="store_true",
        help="Every existing organization (seed leaves existing overrides as they are)",
    )
    parser.add_argument(
        "--value",
        type=_value,
        default=False,
        help="Override value for seed (default false)",
    )
    return parser.parse_args(argv)


async def _organization_ids(session: Any, args: argparse.Namespace) -> list[UUID]:
    if args.organization_id is not None:
        return [args.organization_id]
    rows = await session.execute(select(Organization.id).order_by(Organization.id))
    return list(rows.scalars())


async def _exists(session: Any, organization_id: UUID) -> bool:
    found = await session.execute(select(Organization.id).where(Organization.id == organization_id))
    return found.scalar_one_or_none() is not None


async def _apply(
    session: Any, organization_id: UUID, args: argparse.Namespace, counts: Counts
) -> None:
    repository = FeatureFlagRepository()
    service = FeatureFlagService(repository)
    current = await repository.get(session, organization_id=organization_id, flag_name=FLAG_NAME)
    if args.action == "clear":
        if current is None:
            counts.unchanged += 1
            return
        await service.clear_flag(
            session, organization_id=organization_id, flag_name=FLAG_NAME, allow_operator_only=True
        )
        counts.cleared += 1
        action, metadata = audit_events.FEATURE_FLAG_OVERRIDE_CLEARED, {}
    else:
        if current is not None and (args.all_existing or current.enabled == args.value):
            counts.unchanged += 1
            return
        await service.set_flag(
            session,
            organization_id=organization_id,
            flag_name=FLAG_NAME,
            enabled=args.value,
            reason=REASON,
            overridden_by_user_id=None,
            allow_operator_only=True,
        )
        if current is None:
            counts.created += 1
        else:
            counts.updated += 1
        action, metadata = audit_events.FEATURE_FLAG_OVERRIDE_SET, {"enabled": args.value}
    await AuditLogService().record(
        session,
        organization_id=organization_id,
        user_id=None,
        action=action,
        resource_type="feature_flag",
        resource_id=FLAG_NAME,
        metadata={"flag_name": FLAG_NAME, "source": "operator_script", **metadata},
    )


async def run(
    args: argparse.Namespace,
    *,
    session_factory: Callable[[], Any] = maintenance_session,
    out: Callable[[str], None] = print,
) -> int:
    counts = Counts()
    async with session_factory() as session:
        for organization_id in await _organization_ids(session, args):
            if args.organization_id is not None and not await _exists(session, organization_id):
                counts.missing += 1
                continue
            await _apply(session, organization_id, args, counts)
            # One transaction per organization; the commit drops its cached flag map.
            await session.commit()
    out(counts.line())
    return 1 if counts.missing else 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
