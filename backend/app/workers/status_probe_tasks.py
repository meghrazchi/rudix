"""``ops.status_page.probe`` (R10-05): store the dependency checks for GET /status.

Runs only when ``STATUS_PAGE_PROBES_ENABLED``. It reuses the GET /ready checks (database,
object storage, queue, vector store, ...), calls no LLM, email or payment provider, and
writes one compact result to Redis (``app/domains/admin/services/status_probes.py``) with a
TTL of the stale window. Safe to run any number of times; the message expires after one
interval so a backlog never refreshes a result late.
"""

from __future__ import annotations

from typing import Any

from app.api.health import _readiness_dependencies
from app.clients import redis_client as redis_module
from app.clients.factory import create_redis_client
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.admin.services.status_probes import run_probe, store_result
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

logger = get_logger("workers.status_probe")

STATUS_PAGE_PROBE_TASK = "ops.status_page.probe"


async def probe_once() -> dict[str, Any]:
    """Run one probe round; returns ``{"enabled": bool, "dependencies": {...}}``."""
    if not settings.status_page_probes_enabled:
        return {"enabled": False, "dependencies": {}}
    result = await run_probe(_readiness_dependencies)
    client = redis_module.redis_client
    owned = client is None
    if client is None:
        client = create_redis_client(settings)
    try:
        await store_result(client, result)
    except Exception as exc:
        logger.warning("status.probe.store_failed", error=exc.__class__.__name__)
    finally:
        if owned:
            await client.aclose()
    logger.info(
        "status.probe.completed",
        failed=sorted(name for name, ok in result.dependencies.items() if not ok),
    )
    return {"enabled": True, "dependencies": result.dependencies}


@celery_app.task(name=STATUS_PAGE_PROBE_TASK, bind=True, base=RudixTask, ignore_result=True)
def status_page_probe_task(self: RudixTask) -> dict[str, Any]:
    return run_async(probe_once())
