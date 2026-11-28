"""Shared Prometheus gauges for production infrastructure (0.8.0).

Registered on the shared registry of ``app.core.metrics`` so ``/metrics`` exports them. S1
declares the series; B1 (WebSocket connections), B2 (beat heartbeat), A2 (backup freshness),
and C2 (replica lag) set them and may add setters below. Names never change.

0.9.0 (D1): the beat heartbeat and replica lag gauges carry one fixed label
(``source="beat"``, ``replica="reporting"``) so no sample exists before a value is set;
an unlabelled gauge exported ``0`` from every process, which kept ``absent()`` from ever
firing. Queries without label matchers are unaffected.

``multiprocess_mode`` is explicit on every gauge so prefork workers aggregate them correctly
once multiprocess collection is enabled (B2): ``livesum`` for counts held by live processes,
``max`` for timestamps and lag. Labels are fixed values, never ids or request data.
"""

from __future__ import annotations

import time

from prometheus_client import Counter, Gauge

from app.core.metrics import is_metrics_enabled, registry

CHAT_WS_CONNECTIONS = Gauge(
    "rudix_chat_ws_connections",
    "Open chat WebSocket connections in this process",
    registry=registry,
    multiprocess_mode="livesum",
)
BEAT_HEARTBEAT_TIMESTAMP_SECONDS = Gauge(
    "rudix_beat_heartbeat_timestamp_seconds",
    "Unix time of the last Celery beat heartbeat task run",
    ["source"],
    registry=registry,
    multiprocess_mode="max",
)
# kind: postgres, qdrant, objects, neo4j (contract 5.2.9).
BACKUP_LAST_SUCCESS_TIMESTAMP_SECONDS = Gauge(
    "rudix_backup_last_success_timestamp_seconds",
    "Unix time of the last successful backup by kind, read from the backup marker",
    ["kind"],
    registry=registry,
    multiprocess_mode="max",
)
DB_REPLICA_LAG_SECONDS = Gauge(
    "rudix_db_replica_lag_seconds",
    "Last sampled replication lag of the reporting read replica in seconds",
    ["replica"],
    registry=registry,
    multiprocess_mode="max",
)
# D1: when the lag above was last sampled; alerts ignore a lag value older than 300 s.
DB_REPLICA_LAG_SAMPLE_TIMESTAMP_SECONDS = Gauge(
    "rudix_db_replica_lag_sample_timestamp_seconds",
    "Unix time of the last replication lag sample of the reporting read replica",
    ["replica"],
    registry=registry,
    multiprocess_mode="max",
)
BEAT_HEARTBEAT_SOURCE = "beat"
REPORTING_REPLICA = "reporting"


def set_chat_ws_connections(count: int) -> None:
    if not is_metrics_enabled():
        return
    CHAT_WS_CONNECTIONS.set(max(0, count))


def chat_ws_connection_opened() -> None:
    """B1: one chat WebSocket accepted in this process (``livesum`` across processes)."""
    if not is_metrics_enabled():
        return
    CHAT_WS_CONNECTIONS.inc()


def chat_ws_connection_closed() -> None:
    """B1: one accepted chat WebSocket ended in this process."""
    if not is_metrics_enabled():
        return
    CHAT_WS_CONNECTIONS.dec()


def set_beat_heartbeat_timestamp(timestamp_seconds: float) -> None:
    if not is_metrics_enabled():
        return
    BEAT_HEARTBEAT_TIMESTAMP_SECONDS.labels(source=BEAT_HEARTBEAT_SOURCE).set(timestamp_seconds)


# B2 (R08-09): runs of ``ops.beat.heartbeat``; with the timestamp above it shows that beat
# schedules and a default-pool worker executes.
BEAT_HEARTBEATS_TOTAL = Counter(
    "rudix_beat_heartbeats_total",
    "Celery beat heartbeat task runs",
    registry=registry,
)


def record_beat_heartbeat(timestamp_seconds: float) -> None:
    """B2: one ``ops.beat.heartbeat`` run at ``timestamp_seconds`` (Unix time)."""
    if not is_metrics_enabled():
        return
    BEAT_HEARTBEAT_TIMESTAMP_SECONDS.labels(source=BEAT_HEARTBEAT_SOURCE).set(timestamp_seconds)
    BEAT_HEARTBEATS_TOTAL.inc()


def set_backup_last_success_timestamp(kind: str, timestamp_seconds: float) -> None:
    if not is_metrics_enabled():
        return
    BACKUP_LAST_SUCCESS_TIMESTAMP_SECONDS.labels(kind=kind).set(timestamp_seconds)


def set_db_replica_lag_seconds(lag_seconds: float, *, sampled_at: float | None = None) -> None:
    """One lag sample of the reporting replica: the lag and when it was taken."""
    if not is_metrics_enabled():
        return
    DB_REPLICA_LAG_SECONDS.labels(replica=REPORTING_REPLICA).set(max(0.0, lag_seconds))
    DB_REPLICA_LAG_SAMPLE_TIMESTAMP_SECONDS.labels(replica=REPORTING_REPLICA).set(
        time.time() if sampled_at is None else sampled_at
    )
