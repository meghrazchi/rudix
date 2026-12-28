"""Celery tasks of AI Protect (1.9.0), on the default queue.

- ``ai_security.activity.dispatch`` (beat, every ``AI_SECURITY_DISPATCH_INTERVAL_SECONDS``): finds
  organizations with waiting activity and queues one task each;
- ``ai_security.activity.process``: stores and evaluates one organization's activity, in order;
- ``ai_security.activity.tag_topics``: adds restricted topics to one organization's stored
  activity; separate, because it calls models and must never hold back the detection;
- ``ai_security.partitions.ensure`` and ``ai_security.retention.purge`` (daily): keep upcoming
  monthly partitions in place and apply retention;
- ``ai_security.stats.mark_quiet`` (hourly) and ``ai_security.stats.recount`` (daily): keep the
  daily counts of the insights honest.

All are idempotent and safe under redelivery and a worker kill (see the application modules).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.application.ai_security.daily_stats import mark_quiet_organizations, recount
from app.application.ai_security.dispatch import dispatch_waiting, process_organization
from app.application.ai_security.retention import ensure_partitions, purge_expired
from app.application.ai_security.topic_tagging import dispatch_untagged, tag_organization
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

PROCESS_TASK = "ai_security.activity.process"


def _send(organization_id: UUID) -> None:
    process_activity.delay(organization_id=str(organization_id))


@celery_app.task(
    name="ai_security.activity.dispatch", bind=True, base=RudixTask, ignore_result=True
)
def dispatch_activity(self: RudixTask) -> int:
    """Both steps, so an organization never waits for a schedule of its own."""
    return run_async(dispatch_waiting(_send)) + run_async(dispatch_untagged(_send_topics))


def _send_topics(organization_id: UUID) -> None:
    tag_activity_topics.delay(organization_id=str(organization_id))


@celery_app.task(
    name="ai_security.activity.tag_topics", bind=True, base=RudixTask, ignore_result=True
)
def tag_activity_topics(self: RudixTask, *, organization_id: str) -> bool:
    """One batch of one organization; the dispatcher picks up what is left or failed."""
    parsed = UUID(organization_id)
    more = run_async(tag_organization(parsed))
    if more:
        _send_topics(parsed)
    return more


@celery_app.task(name=PROCESS_TASK, bind=True, base=RudixTask, ignore_result=True)
def process_activity(self: RudixTask, *, organization_id: str) -> bool:
    """One organization's backlog; a failure is picked up again by the dispatcher."""
    parsed = UUID(organization_id)
    more = run_async(process_organization(parsed))
    if more:
        _send(parsed)
    return more


@celery_app.task(
    name="ai_security.partitions.ensure", bind=True, base=RudixTask, ignore_result=True
)
def ensure_activity_partitions(self: RudixTask) -> list[str]:
    return run_async(ensure_partitions())


@celery_app.task(name="ai_security.retention.purge", bind=True, base=RudixTask, ignore_result=True)
def purge_activity(self: RudixTask) -> dict[str, Any]:
    return run_async(purge_expired())


@celery_app.task(name="ai_security.stats.mark_quiet", bind=True, base=RudixTask, ignore_result=True)
def mark_quiet_days(self: RudixTask) -> int:
    return run_async(mark_quiet_organizations())


@celery_app.task(name="ai_security.stats.recount", bind=True, base=RudixTask, ignore_result=True)
def recount_stats(self: RudixTask) -> dict[str, int]:
    return run_async(recount())
