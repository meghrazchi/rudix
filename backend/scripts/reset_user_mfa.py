"""Operator reset of a user's MFA when no other owner can do it (0.9.0, R09-02).

For a sole owner who lost both the authenticator and the recovery codes. Same effect as the
owner reset: factors and recovery codes removed, every session and pending MFA token revoked,
a security alert emailed, and an ``auth.mfa.reset_by_owner`` audit row with actor
``operator-script`` in the user's home organisation.

Usage (inside the API container, with the production environment):
    python scripts/reset_user_mfa.py --email owner@example.com --reason "lost device" --confirm

Without ``--confirm`` it only reports what it would do.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.repository import AuthRepository
from app.db.session import SessionLocal
from app.domains.auth.services.mfa_reset import reset_user_mfa
from app.domains.auth.services.mfa_service import MfaService
from app.domains.email.account.queue import send_queued_emails


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reset a user's multi-factor authentication.")
    parser.add_argument("--email", required=True, help="Email of the user to reset")
    parser.add_argument("--reason", required=True, help="Why (stored in the audit row)")
    parser.add_argument("--confirm", action="store_true", help="Apply the reset")
    return parser.parse_args(argv)


async def run(
    args: argparse.Namespace,
    *,
    session_factory: Callable[[], Any] = SessionLocal,
    out: Callable[[str], None] = print,
) -> int:
    if len(args.reason.strip()) < 3:
        out("A reason of at least 3 characters is required.")
        return 2
    session: AsyncSession
    async with session_factory() as session:
        user = await AuthRepository().get_user_by_email(session, email=args.email.strip().lower())
        if user is None:
            out("No user with that email.")
            return 1
        enrolled = await MfaService().has_active_factor(session, user.id)
        if not args.confirm:
            out(f"Dry run: user {user.id} has an active factor: {enrolled}. Add --confirm.")
            return 0
        organization_id = user.organization_id or next(
            (membership.organization_id for membership in user.memberships), None
        )
        if organization_id is None:
            out("The user has no organisation to record the audit row in.")
            return 1
        outcome = await reset_user_mfa(
            session,
            user=user,
            organization_id=organization_id,
            actor_user_id=None,
            actor="operator-script",
            reason=args.reason,
            request=None,
            now=datetime.now(UTC),
        )
        await session.commit()
        await send_queued_emails(session)
    out(
        f"MFA reset for user {user.id}: {outcome.factors_removed} factor(s) removed, "
        f"{outcome.sessions_revoked} session(s) revoked."
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
