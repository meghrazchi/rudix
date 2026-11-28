"""Account beat and background tasks (0.9.0).

* ``auth.tokens.purge_expired`` (S1, daily 03:25 UTC on the default queue): deletes
  single-use account tokens that expired, or were consumed, more than
  ``AUTH_ONE_TIME_TOKEN_RETENTION_HOURS`` ago. Tokens carry no tenant data worth keeping
  once unusable. Cross-tenant, so it uses ``maintenance_session()``; idempotent (a rerun
  finds nothing left to delete).

* ``auth.account.send_password_reset`` and ``auth.account.send_verification`` (A1, email
  queue): enqueued by ``POST /auth/forgot-password`` and ``POST /auth/resend-verification``
  with the address only. The task looks the user up, mints the token, and sends the mail
  (``account_recovery_service``); the raw token never enters task arguments, results,
  ``FailedJob`` rows, or logs. Logs carry a short email hash. Not retried: a retry could
  send a second link, and the user can ask again.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from app.core.config import settings
from app.core.logging import get_logger
from app.db.session import SessionLocal, maintenance_session
from app.db.tenant_context import bind_worker_tenant
from app.domains.auth.services import account_recovery_service as recovery
from app.domains.auth.services import one_time_tokens
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

PURGE_EXPIRED_TOKENS_TASK = "auth.tokens.purge_expired"

_logger = get_logger("events.auth.tokens")


async def purge_expired_tokens(now: datetime) -> dict[str, Any]:
    cutoff = now - timedelta(hours=settings.auth_one_time_token_retention_hours)
    async with maintenance_session() as session:
        purged = await one_time_tokens.purge_expired(session, cutoff)
        await session.commit()
    _logger.info("auth.tokens.purge_completed", purged=purged, cutoff=cutoff.isoformat())
    return {"purged": purged, "cutoff": cutoff.isoformat()}


@celery_app.task(name=PURGE_EXPIRED_TOKENS_TASK, bind=True, base=RudixTask, ignore_result=True)
def purge_expired_tokens_task(self: RudixTask) -> dict[str, Any]:
    """Delete unusable single-use account tokens past the retention window."""
    return run_async(purge_expired_tokens(datetime.now(UTC)))


# v090-A1
SEND_PASSWORD_RESET_TASK = "auth.account.send_password_reset"
SEND_VERIFICATION_TASK = "auth.account.send_verification"

_account_logger = get_logger("events.auth.account")


async def run_account_mail(*, email: str, ip: str | None, purpose: str) -> recovery.MailOutcome:
    """Look up the user's home organisation, then send inside that tenant binding."""
    send = (
        recovery.send_password_reset if purpose == "password_reset" else recovery.send_verification
    )
    async with SessionLocal() as lookup_session:
        organization_id = await recovery.lookup_user_organization(lookup_session, email=email)
    with bind_worker_tenant(organization_id):
        async with SessionLocal() as session:
            outcome = await send(session, email=email, ip=ip)
            await session.commit()
    return outcome


def _run_mail_task(email: str, ip: str | None, purpose: str) -> dict[str, Any]:
    outcome = run_async(run_account_mail(email=email, ip=ip, purpose=purpose))
    _account_logger.info(
        "auth.account.task_completed",
        purpose=purpose,
        outcome=outcome,
        email_hash=recovery.short_email_hash(email),
    )
    return {"outcome": outcome}


@celery_app.task(name=SEND_PASSWORD_RESET_TASK, bind=True, base=RudixTask, ignore_result=True)
def send_password_reset_task(
    self: RudixTask, *, email: str, ip: str | None = None, email_hash: str | None = None
) -> dict[str, Any]:
    """Send a password reset link when the address belongs to an eligible user."""
    return _run_mail_task(email, ip, "password_reset")


@celery_app.task(name=SEND_VERIFICATION_TASK, bind=True, base=RudixTask, ignore_result=True)
def send_verification_task(
    self: RudixTask, *, email: str, ip: str | None = None, email_hash: str | None = None
) -> dict[str, Any]:
    """Send an email verification link when the address still needs one."""
    return _run_mail_task(email, ip, "email_verification")
