"""AI Protect settings (1.9.0): activity events, detection policies, issues.

``FEATURE_ENABLE_AI_SECURITY_MONITORING`` is off by default and also an F159 flag
(``ai_security_monitoring``), so an organization override can turn it on for one
organization. With it off nothing is recorded and no request does extra work.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AiSecuritySettings(BaseModel):
    # R19-02 to R19-04: activity events, detection, and issues.
    feature_enable_ai_security_monitoring: bool = False

    # R19-01: scope labels.
    ai_security_max_scope_labels: int = Field(default=1000, ge=1, le=10_000)
    ai_security_max_labels_per_target: int = Field(default=20, ge=1, le=100)

    # R19-02: activity events. A process remembers whether monitoring is on for an
    # organization for this long, so a flag change takes at most this long to apply.
    ai_security_flag_memo_seconds: int = Field(default=30, ge=1, le=600)
    # Ids kept per event; ``document_count`` always holds the real number.
    ai_security_event_max_document_ids: int = Field(default=100, ge=1, le=500)
    # Beat interval of the dispatcher that finds organizations with unprocessed activity.
    ai_security_dispatch_interval_seconds: int = Field(default=5, ge=1, le=300)
    ai_security_dispatch_max_organizations: int = Field(default=100, ge=1, le=5000)
    # An organization is not dispatched again within this time unless its task finished.
    ai_security_dispatch_lease_seconds: int = Field(default=300, ge=30, le=3600)
    # Outbox rows per ingest transaction and batches per task run.
    ai_security_ingest_batch_size: int = Field(default=200, ge=1, le=2000)
    ai_security_max_batches_per_run: int = Field(default=20, ge=1, le=1000)
    # R19-03: events evaluated per transaction, evidence links per issue, and policies.
    ai_security_evaluate_batch_size: int = Field(default=500, ge=1, le=5000)
    ai_security_issue_max_events: int = Field(default=500, ge=10, le=5000)
    ai_security_max_policies: int = Field(default=50, ge=10, le=500)
    # R19-04: from this severity on, a new issue notifies reviewers (in-app and email).
    ai_security_notify_min_severity: Literal["low", "medium", "high", "critical"] = "high"
    # Calls without an open transaction (MCP) are buffered in memory up to this many events.
    ai_security_detached_buffer_size: int = Field(default=1000, ge=1, le=100_000)
    # D29: retention defaults; an organization may set its own.
    ai_security_event_retention_days: int = Field(default=90, ge=7, le=730)
    ai_security_issue_retention_days: int = Field(default=365, ge=30, le=3650)
    ai_security_retention_batch_size: int = Field(default=2000, ge=100, le=20_000)
    ai_security_retention_max_batches: int = Field(default=500, ge=1, le=100_000)
    # R19-08: the nightly task counts today and this many days before it again. Events are kept
    # for at least 7 days, so their counts can always be found again.
    ai_security_stats_recount_days: int = Field(default=3, ge=1, le=6)
    ai_security_partition_months_ahead: int = Field(default=2, ge=1, le=12)
