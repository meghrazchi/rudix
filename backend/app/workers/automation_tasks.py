"""Celery adapters of the automation engine (AU-03, AU-05). The logic is in
``app/application/automations``."""

from __future__ import annotations

from uuid import UUID

from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app


@celery_app.task(name="automations.poll", bind=True, base=RudixTask, ignore_result=True)
def poll_automations(self: RudixTask) -> dict[str, int]:
    from app.application.automations.polling import poll

    return run_async(poll())


@celery_app.task(name="automations.run.execute", bind=True, base=RudixTask, ignore_result=True)
def execute_automation_run(self: RudixTask, run_id: str, organization_id: str) -> str:
    """A repeated message finds the run taken or ended and does nothing."""
    from app.application.automations.executing import execute

    return run_async(execute(run_id=UUID(run_id), organization_id=UUID(organization_id)))


@celery_app.task(name="automations.wake", bind=True, base=RudixTask, ignore_result=True)
def wake_automations(self: RudixTask, organization_id: str, reason: str) -> int:
    from app.application.automations.waking import wake

    return run_async(wake(organization_id=UUID(organization_id), reason=reason))


@celery_app.task(name="automations.deliver", bind=True, base=RudixTask, ignore_result=True)
def deliver_automation_result(self: RudixTask, result_id: str, organization_id: str) -> str:
    from app.application.automations.delivering import deliver

    return run_async(deliver(result_id=UUID(result_id), organization_id=UUID(organization_id)))


@celery_app.task(name="automations.email", bind=True, base=RudixTask, ignore_result=True)
def email_automation_results(
    self: RudixTask, organization_id: str, user_id: str, window: int
) -> int:
    from app.application.automations.delivering import send_email

    return run_async(
        send_email(organization_id=UUID(organization_id), user_id=UUID(user_id), window=window)
    )


@celery_app.task(name="automations.maintain", bind=True, base=RudixTask, ignore_result=True)
def maintain_automations(self: RudixTask) -> dict[str, int]:
    from app.application.automations.retention import purge

    return run_async(purge())
