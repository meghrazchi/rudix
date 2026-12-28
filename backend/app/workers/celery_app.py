import logging
import os
from time import perf_counter
from typing import Any

from celery import Celery  # type: ignore[import-untyped]
from celery.schedules import crontab  # type: ignore[import-untyped]
from celery.signals import (  # type: ignore[import-untyped]
    celeryd_after_setup,
    task_failure,
    task_postrun,
    task_prerun,
    task_retry,
    worker_init,
    worker_process_init,
    worker_process_shutdown,
    worker_ready,
)

from app.clients.neo4j_client import init_neo4j
from app.clients.rabbitmq_client import rabbitmq_broker_url, redis_result_backend_url
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.metrics import is_metrics_enabled, record_celery_task
from app.core.sentry import init_sentry
from app.workers.dead_letter import install_worker_bootsteps
from app.workers.queues import build_task_queues, queue_conf
from app.workers.time_limits import (
    ConsumerTimeoutConfigError,
    check_consumer_timeout,
    time_limit_conf,
)


def _route(queue: str) -> dict[str, str]:
    return {"queue": queue, "routing_key": queue}


# Task modules. Later work packages add theirs directly after their marker.
INCLUDE: list[str] = [
    "app.workers.document_tasks",
    "app.workers.document_reaper_tasks",
    "app.workers.email_tasks",
    "app.workers.account_email_tasks",
    "app.workers.evaluation_tasks",
    "app.workers.connector_sync_tasks",
    "app.workers.agent_tasks",
    "app.workers.usage_touch_tasks",
    "app.workers.safety_eval_tasks",
    "app.workers.retention_tasks",
    # anchor: S2
    "app.workers.ingestion.tasks",
    "app.workers.outbox_tasks",
    # anchor: A2
    "app.workers.vector_index_tasks",
    # anchor: A3
    # evaluations.run lives here; app.workers.evaluation_tasks is its facade (R06-12).
    "app.workers.evaluation.tasks",
    # anchor: B1
    "app.workers.chunk_backfill_tasks",
    # anchor: C1
    # anchor: C2
    # anchor: D1
    # anchor: v080-A2
    "app.workers.backup_tasks",
    # anchor: v080-B2
    "app.workers.ops_tasks",
    # anchor: v090-S1
    "app.workers.account_tasks",
    # anchor: v090-A1
    # anchor: v090-B1
    "app.workers.billing_tasks",
    # anchor: v090-D1
    # anchor: v100-B1
    "app.workers.billing_retention_tasks",
    # anchor: v100-D2
    "app.workers.status_probe_tasks",
    # 1.2.0 (R12-09): rolling chat session summaries.
    "app.workers.chat_history_tasks",
    # 1.4.0 (R14-03): document relation sync after changes outside ingestion.
    "app.workers.graph_relation_tasks",
    # 1.7.0 (R17-03): organization archive jobs and retention.
    "app.workers.portability_tasks",
    "app.workers.portability_import_tasks",
    # 1.9.0 (AI Protect).
    "app.workers.ai_security_tasks",
    "app.workers.data_scan_tasks",
    "app.workers.webhook_tasks",
    # AU-03: automations.
    "app.workers.automation_tasks",
]

# Stage tasks of the staged ingestion chain (R06-01): extract..chunk on the processing
# queue, embed/index/finalize on the embedding queue, graph extraction on its own queue.
_INGEST_PROCESSING_STAGES = ("extract", "clean_detect", "dlp", "chunk")
_INGEST_EMBEDDING_STAGES = ("embed", "index", "finalize")

TASK_ROUTES: dict[str, dict[str, str]] = {
    "documents.process": _route(settings.celery_queue_documents_processing),
    "documents.delete": _route(settings.celery_queue_documents_deletion),
    "documents.reindex": _route(settings.celery_queue_documents_reindex),
    "evaluations.run": _route(settings.celery_queue_evaluations),
    # 1.8.0 (R18-02): control task, no model calls.
    "evaluations.runs.recover": _route(settings.celery_task_default_queue),
    "evaluations.schedules.run_due": _route(settings.celery_task_default_queue),
    "evaluations.judge.calibrate": _route(settings.celery_queue_evaluations),
    "connectors.sync.run": _route(settings.celery_queue_connector_sync),
    "connectors.sync.schedule_poll": _route(settings.celery_queue_connector_sync),
    "documents.graph_reindex": _route(settings.celery_queue_documents_reindex),
    "documents.backfill": _route(settings.celery_queue_documents_reindex),
    "safety_evals.run": _route(settings.celery_queue_evaluations),
    "agents.approvals.expire": _route(settings.celery_task_default_queue),
    "agents.traces.purge": _route(settings.celery_task_default_queue),
    "usage.touch.flush": _route(settings.celery_task_default_queue),
    "documents.reap_stale": _route(settings.celery_task_default_queue),
    "maintenance.retention.purge": _route(settings.celery_task_default_queue),
    "maintenance.partitions.ensure": _route(settings.celery_task_default_queue),
    "app.workers.email_tasks.send_transactional_email": _route(settings.celery_queue_email),
    "app.workers.account_email_tasks.send_account_email": _route(settings.celery_queue_email),
    # anchor: S2
    **{
        f"documents.ingest.{stage}": _route(settings.celery_queue_documents_processing)
        for stage in _INGEST_PROCESSING_STAGES
    },
    **{
        f"documents.ingest.{stage}": _route(settings.celery_queue_documents_embedding)
        for stage in _INGEST_EMBEDDING_STAGES
    },
    "documents.graph_extract": _route(settings.celery_queue_documents_graph),
    "documents.graph_relations": _route(settings.celery_queue_documents_graph),
    "documents.graph_relations_sync": _route(settings.celery_queue_documents_graph),
    "documents.graph_relations_repair": _route(settings.celery_queue_documents_graph),
    "documents.graph_relations_backfill": _route(settings.celery_queue_documents_graph),
    "outbox.relay": _route(settings.celery_task_default_queue),
    "documents.stage_artifacts.purge": _route(settings.celery_task_default_queue),
    # anchor: A2
    "vector_index.build": _route(settings.celery_queue_documents_reindex),
    "vector_index.drop_retired": _route(settings.celery_task_default_queue),
    "vector_index.org_build": _route(settings.celery_queue_documents_reindex),
    "vector_index.org_purge": _route(settings.celery_task_default_queue),
    # anchor: A3
    # anchor: B1
    "documents.chunks.backfill_tenant": _route(settings.celery_queue_documents_reindex),
    # anchor: C1
    # anchor: C2
    "agents.run.execute": _route(settings.celery_queue_agents),
    "agents.run.resume": _route(settings.celery_queue_agents),
    "agents.runs.reap": _route(settings.celery_task_default_queue),
    # anchor: D1
    "connectors.sync.reap": _route(settings.celery_queue_connector_sync),
    # anchor: v080-A2
    "ops.backups.check_freshness": _route(settings.celery_task_default_queue),
    # anchor: v080-B2
    "ops.beat.heartbeat": _route(settings.celery_task_default_queue),
    # anchor: v090-S1
    "auth.tokens.purge_expired": _route(settings.celery_task_default_queue),
    # 1.2.0 (R12-09)
    "chat.history.summarize": _route(settings.celery_task_default_queue),
    # anchor: v090-A1
    "auth.account.send_password_reset": _route(settings.celery_queue_email),
    "auth.account.send_verification": _route(settings.celery_queue_email),
    # anchor: v090-B1
    "billing.reconcile_subscriptions": _route(settings.celery_task_default_queue),
    "billing.enforce_grace_periods": _route(settings.celery_task_default_queue),
    # anchor: v090-D1
    # anchor: v100-B1
    "billing.purge_webhook_events": _route(settings.celery_task_default_queue),
    # anchor: v100-D2
    "ops.status_page.probe": _route(settings.celery_task_default_queue),
    # 1.7.0 (R17-03)
    "portability.archives.purge_expired": _route(settings.celery_task_default_queue),
    "portability.export.run": _route(settings.celery_queue_portability),
    "portability.import.validate": _route(settings.celery_queue_portability),
    "portability.import.apply": _route(settings.celery_queue_portability),
    # 1.9.0 (AI Protect)
    "ai_security.activity.dispatch": _route(settings.celery_task_default_queue),
    "ai_security.activity.process": _route(settings.celery_task_default_queue),
    "ai_security.activity.tag_topics": _route(settings.celery_task_default_queue),
    "webhooks.deliver_event": _route(settings.celery_task_default_queue),
    "ai_security.partitions.ensure": _route(settings.celery_task_default_queue),
    "ai_security.retention.purge": _route(settings.celery_task_default_queue),
    "ai_security.stats.mark_quiet": _route(settings.celery_task_default_queue),
    "ai_security.stats.recount": _route(settings.celery_task_default_queue),
    "ai_security.rescan.run": _route(settings.celery_task_default_queue),
    "ai_security.document.rescan": _route(settings.celery_task_default_queue),
    "ai_security.rescan.resume": _route(settings.celery_task_default_queue),
    "ai_security.over_shared.refresh": _route(settings.celery_task_default_queue),
    **{
        f"automations.{task}": _route(settings.celery_queue_automations)
        for task in ("poll", "run.execute", "wake", "deliver", "email", "maintain")
    },
}

BEAT_SCHEDULE: dict[str, dict[str, Any]] = {
    "connector-sync-schedule-poll": {
        "task": "connectors.sync.schedule_poll",
        "schedule": settings.connector_sync_schedule_poll_interval_seconds,
    },
    "agent-approvals-expire": {
        "task": "agents.approvals.expire",
        "schedule": 60,
    },
    "usage-touch-flush": {
        "task": "usage.touch.flush",
        "schedule": settings.usage_touch_flush_interval_seconds,
    },
    "documents-reap-stale": {
        "task": "documents.reap_stale",
        "schedule": settings.document_reaper_interval_seconds,
    },
    "maintenance-retention-purge": {
        "task": "maintenance.retention.purge",
        "schedule": crontab(hour=3, minute=15),
    },
    "agents-traces-purge": {
        "task": "agents.traces.purge",
        "schedule": crontab(hour=3, minute=30),
    },
    "maintenance-partitions-ensure": {
        "task": "maintenance.partitions.ensure",
        "schedule": crontab(hour=3, minute=45),
    },
    # anchor: S2
    "outbox-relay": {
        "task": "outbox.relay",
        "schedule": settings.outbox_relay_interval_seconds,
    },
    "documents-stage-artifacts-purge": {
        "task": "documents.stage_artifacts.purge",
        "schedule": crontab(hour=4, minute=5),
    },
    # anchor: A2
    "vector-index-drop-retired": {
        "task": "vector_index.drop_retired",
        "schedule": crontab(hour=4, minute=35),
    },
    # anchor: A3
    # anchor: B1
    # anchor: C1
    # anchor: C2
    "agents-runs-reap": {
        "task": "agents.runs.reap",
        "schedule": settings.agent_run_reap_interval_seconds,
    },
    # anchor: D1
    # 1.8.0 (R18-02): re-enqueue or fail evaluation runs that lost their worker.
    "evaluations-runs-recover": {
        "task": "evaluations.runs.recover",
        "schedule": settings.evaluation_stuck_run_check_interval_seconds,
    },
    # 1.8.0 (R18-11): start due evaluation schedules and report regressions.
    "evaluations-schedules-run-due": {
        "task": "evaluations.schedules.run_due",
        "schedule": settings.evaluation_schedule_poll_interval_seconds,
    },
    "connector-sync-reap": {
        "task": "connectors.sync.reap",
        "schedule": settings.connector_sync_reap_interval_seconds,
    },
    # anchor: v080-A2
    "ops-backups-check-freshness": {
        "task": "ops.backups.check_freshness",
        "schedule": settings.backup_freshness_interval_seconds,
    },
    # anchor: v080-B2
    # R08-09: beat liveness; a heartbeat not run within one interval expires unexecuted.
    "ops-beat-heartbeat": {
        "task": "ops.beat.heartbeat",
        "schedule": settings.beat_heartbeat_interval_seconds,
        "options": {"expires": settings.beat_heartbeat_interval_seconds},
    },
    # anchor: v090-S1
    "auth-tokens-purge-expired": {
        "task": "auth.tokens.purge_expired",
        "schedule": crontab(hour=3, minute=25),
    },
    # anchor: v090-A1
    # anchor: v090-B1
    "billing-reconcile-subscriptions": {
        "task": "billing.reconcile_subscriptions",
        "schedule": settings.billing_reconcile_interval_seconds,
    },
    "billing-enforce-grace-periods": {
        "task": "billing.enforce_grace_periods",
        "schedule": crontab(minute=10),
    },
    # anchor: v090-D1
    # anchor: v100-B1
    "billing-purge-webhook-events": {
        "task": "billing.purge_webhook_events",
        "schedule": crontab(hour=3, minute=40),
    },
    # 1.7.0 (R17-03): delete expired organization archives and uploads.
    "portability-archives-purge-expired": {
        "task": "portability.archives.purge_expired",
        "schedule": settings.portability_retention_interval_seconds,
    },
    # 1.9.0 (R19-02): a no-op query while no organization has monitoring on.
    "ai-security-activity-dispatch": {
        "task": "ai_security.activity.dispatch",
        "schedule": settings.ai_security_dispatch_interval_seconds,
        "options": {"expires": settings.ai_security_dispatch_interval_seconds * 6},
    },
    "ai-security-rescan-resume": {
        "task": "ai_security.rescan.resume",
        "schedule": 300,
        "options": {"expires": 300},
    },
    "ai-security-over-shared-refresh": {
        "task": "ai_security.over_shared.refresh",
        "schedule": settings.ai_security_over_shared_interval_seconds,
        "options": {"expires": settings.ai_security_over_shared_interval_seconds},
    },
    "ai-security-partitions-ensure": {
        "task": "ai_security.partitions.ensure",
        "schedule": crontab(hour=2, minute=20),
    },
    "ai-security-retention-purge": {
        "task": "ai_security.retention.purge",
        "schedule": crontab(hour=2, minute=40),
    },
    # 1.9.0 (R19-08): tells quiet days from days on which nobody watched.
    "ai-security-stats-mark-quiet": {
        "task": "ai_security.stats.mark_quiet",
        "schedule": crontab(minute=10),
        "options": {"expires": 3600},
    },
    "ai-security-stats-recount": {
        "task": "ai_security.stats.recount",
        "schedule": crontab(hour=1, minute=20),
    },
    # R14-06: re-queues documents whose relation sync failed; a no-op while the graph is off.
    "documents-graph-relations-repair": {
        "task": "documents.graph_relations_repair",
        "schedule": settings.graph_similarity_repair_interval_seconds,
    },
    # anchor: v100-D2
    # R10-05: the task is a no-op unless STATUS_PAGE_PROBES_ENABLED.
    "ops-status-page-probe": {
        "task": "ops.status_page.probe",
        "schedule": settings.status_page_probe_interval_seconds,
        "options": {"expires": settings.status_page_probe_interval_seconds},
    },
    # AU-03: a few indexed queries while nothing is due.
    "automations-poll": {
        "task": "automations.poll",
        "schedule": settings.automation_poll_seconds,
        "options": {"expires": settings.automation_poll_seconds},
    },
    "automations-maintain": {
        "task": "automations.maintain",
        "schedule": crontab(hour=3, minute=5),
    },
}


celery_app = Celery(
    "rag_backend",
    broker=rabbitmq_broker_url(),
    backend=redis_result_backend_url(),
    include=INCLUDE,
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="UTC",
    task_track_started=True,
    task_default_queue=settings.celery_task_default_queue,
    task_default_routing_key=settings.celery_task_default_queue,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=settings.celery_worker_prefetch_multiplier,
    task_publish_retry=True,
    task_publish_retry_policy={
        "max_retries": settings.celery_task_max_retries,
        "interval_start": 0,
        "interval_step": 1,
        "interval_max": settings.celery_retry_backoff_max_seconds,
    },
    # anchor: C1 (queue declarations, limits, recycling; R06-03, R06-05)
    task_queues=build_task_queues(settings),
    **queue_conf(settings),
    **time_limit_conf(settings),
    beat_schedule=BEAT_SCHEDULE,
    task_routes=TASK_ROUTES,
)

configure_logging(
    settings.log_level,
    environment=settings.environment.value,
    log_format=settings.log_format.value,
)


install_worker_bootsteps(celery_app)
import app.workers.queue_metrics  # noqa: E402,F401 — connects the queue wait signals


@worker_init.connect
def _check_worker_limits(*_: object, **__: object) -> None:
    """Refuse to start (production, staging) when a hard limit reaches the consumer timeout.

    Celery logs and swallows ``Exception`` from signal handlers; ``SystemExit`` stops it.
    """
    try:
        check_consumer_timeout(settings)
    except ConsumerTimeoutConfigError as exc:
        raise SystemExit(str(exc)) from exc


@celeryd_after_setup.connect
def _publish_pool_size(sender: Any = None, instance: Any = None, **__: object) -> None:
    """The page worker budget reserves memory for every process of this pool. Set in the
    environment before the pool starts, because forked and spawned children inherit it."""
    from app.workers.ingestion.page_workers.slots import POOL_SIZE_ENV

    autoscale_max = getattr(instance, "max_concurrency", None) or 0
    os.environ[POOL_SIZE_ENV] = str(max(int(instance.concurrency or 1), int(autoscale_max)))


@worker_init.connect
def _remove_stale_copies(*_: object, **__: object) -> None:
    """Document copies of a killed worker; a failure must not keep the worker from starting."""
    from app.workers.ingestion.temp_files import remove_stale_copies

    try:
        remove_stale_copies()
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "worker.stale_copy_cleanup_failed: %s", type(exc).__name__
        )


@worker_process_init.connect
def _initialize_worker(*_: object, **__: object) -> None:
    import app.models  # noqa: F401 — ensure all SQLAlchemy mappers are registered

    init_sentry(runtime="worker")
    _init_worker_tracing()
    from app.workers.async_runtime import reset_worker_loop_after_fork, run_async

    # A child forked after the main process used the database or an event loop (dead-letter
    # consumer, hard time-limit on_failure, child recycling) must not share them (R06-03).
    reset_worker_loop_after_fork()
    from app.db.session import engine

    run_async(engine.dispose(close=False))
    from app.application.realtime.publisher import use_worker_redis

    # R07-07: realtime events from worker transactions use a process-local Redis client.
    use_worker_redis()
    run_async(init_neo4j())
    _bootstrap_qdrant()


def _init_worker_tracing() -> None:
    """R08-10: per child (after fork), so the span exporter thread lives in the child.

    Installs the Celery consumer side (``traceparent`` from message headers) and the
    producer side for tasks the child publishes. A no-op while TRACING_ENABLED=false.
    """
    from app.core.tracing import init_tracing

    try:
        init_tracing("worker")
    except Exception as exc:
        logging.getLogger(__name__).warning("worker.tracing_init_failed: %s", type(exc).__name__)


def _bootstrap_qdrant() -> None:
    """R06-07: create or check the collection once per worker process, not per write.

    A Qdrant outage must not stop the worker from starting; the write path recreates a
    missing collection once when Qdrant answers 404 (``QdrantService``).
    """
    from app.clients import qdrant_client as qdrant_module

    try:
        qdrant_module.init_qdrant()
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "worker.qdrant_bootstrap_failed: %s", type(exc).__name__
        )
    _reconcile_vector_index()


def _reconcile_vector_index() -> None:
    """R06-08: load the generation registry (and register a changed model) per process."""
    from app.domains.vector_index.services.startup import reconcile_on_startup
    from app.workers.async_runtime import run_async

    try:
        run_async(reconcile_on_startup())
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "worker.vector_index_reconcile_failed: %s", type(exc).__name__
        )


@worker_process_shutdown.connect
def _shutdown_worker(*_: object, **__: object) -> None:
    from app.clients.qdrant_client import close_async_qdrant_clients, close_qdrant
    from app.workers.async_runtime import run_async

    try:
        run_async(close_async_qdrant_clients())
        close_qdrant()
    except Exception as exc:
        logging.getLogger(__name__).warning("worker.qdrant_close_failed: %s", type(exc).__name__)
    _mark_metrics_process_dead()
    from app.core.tracing import shutdown_tracing

    shutdown_tracing()


def _mark_metrics_process_dead() -> None:
    """R08-09: drop this child's live gauge files (multiprocess mode only)."""
    from app.core.metrics_server import mark_current_process_dead

    try:
        mark_current_process_dead()
    except Exception as exc:
        logging.getLogger(__name__).warning(
            "worker.metrics_mark_dead_failed: %s", type(exc).__name__
        )


@worker_ready.connect
def _on_worker_ready(*_: object, **__: object) -> None:
    """R08-09: the main process serves /metrics (authenticated, multiprocess-aware)."""
    if not settings.worker_metrics_enabled:
        return
    from app.core.metrics import registry
    from app.core.metrics_server import start_metrics_server, warn_if_metrics_auth_disabled

    warn_if_metrics_auth_disabled(settings, runtime="worker")
    try:
        start_metrics_server(settings.worker_metrics_port, config=settings, app_registry=registry)
    except OSError as exc:
        logging.getLogger(__name__).warning("worker.metrics_server_failed: %s", type(exc).__name__)
    _start_metrics_compactor()


def _start_metrics_compactor() -> None:
    """D1 (0.9.0): merge dead children's metric files in the main process (multiprocess)."""
    from app.core.metrics_server import multiprocess_dir
    from app.workers.metrics_compaction import start_compactor

    path = multiprocess_dir() if settings.worker_metrics_multiprocess else None
    start_compactor(path, enabled=settings.worker_metrics_compact_dead_files)


_task_start_times: dict[str, float] = {}


@task_prerun.connect
def _on_task_prerun(task_id: str, task: Any, *args: object, **kwargs: object) -> None:
    if not is_metrics_enabled():
        return
    _task_start_times[task_id] = perf_counter()
    queue = getattr(task.request, "delivery_info", {}).get("routing_key", "default") or "default"
    record_celery_task(task_name=task.name, queue=queue, status="started")


@task_postrun.connect
def _on_task_postrun(task_id: str, task: Any, state: str, *args: object, **kwargs: object) -> None:
    if not is_metrics_enabled():
        return
    started_at = _task_start_times.pop(task_id, None)
    duration = perf_counter() - started_at if started_at is not None else None
    queue = getattr(task.request, "delivery_info", {}).get("routing_key", "default") or "default"
    record_celery_task(
        task_name=task.name, queue=queue, status=state.lower(), duration_seconds=duration
    )


@task_retry.connect
def _on_task_retry(request: Any, reason: Any, *args: object, **kwargs: object) -> None:
    if not is_metrics_enabled():
        return
    queue = getattr(request, "delivery_info", {}).get("routing_key", "default") or "default"
    task_name = getattr(request, "task", "unknown")
    record_celery_task(task_name=task_name, queue=queue, status="retry")


@task_failure.connect
def _on_task_failure(task_id: str, exception: Any, *args: object, **kwargs: object) -> None:
    if not is_metrics_enabled():
        return
    sender = kwargs.get("sender")
    task_name = getattr(sender, "name", "unknown")
    record_celery_task(task_name=task_name, queue="default", status="failed")


init_sentry(runtime="worker")
