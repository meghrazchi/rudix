"""Automations (AU-02): recipes that run for a person at a time or when something changes.

Everything is read at call time. The amounts are starting values, not measurements
(docs/roadmap/AGENT_AUTOMATIONS_PLAN.md, section 8).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class AutomationSettings(BaseModel):
    # F159 flag ``automations``; off hides the feature and starts nothing.
    feature_enable_automations: bool = False
    # Operator switches: no run starts anywhere; one recipe does not start (comma separated).
    automations_paused: bool = False
    automations_disabled_recipes: str = ""
    automation_poll_seconds: int = Field(default=60, ge=10, le=3600)
    automation_poll_batch: int = Field(default=50, ge=1, le=500)
    automation_min_interval_minutes: int = Field(default=60, ge=5, le=10_080)
    # A run is delayed by up to this long, always the same for one automation, so that
    # everybody's Monday 08:00 does not start in the same minute. 0 turns it off.
    automation_start_spread_seconds: int = Field(default=600, ge=0, le=3600)
    # Changes are collected this long before an event automation looks at them.
    automation_event_debounce_seconds: int = Field(default=600, ge=0, le=86_400)
    automation_run_timeout_seconds: int = Field(default=240, ge=10, le=280)
    automation_lease_seconds: int = Field(default=300, ge=30, le=3600)
    automation_max_attempts: int = Field(default=3, ge=1, le=10)
    automation_failures_before_pause: int = Field(default=3, ge=1, le=20)
    automation_org_concurrency: int = Field(default=2, ge=1, le=100)
    automation_user_concurrency: int = Field(default=1, ge=1, le=20)
    automation_max_active_per_user: int = Field(default=10, ge=1, le=1000)
    automation_max_active_per_org: int = Field(default=200, ge=1, le=100_000)
    # Previews and "Run now" together, per person.
    automation_manual_runs_per_hour: int = Field(default=10, ge=1, le=1000)
    automation_run_max_cost_usd: float = Field(default=0.25, gt=0, le=100)
    automation_org_monthly_budget_usd: float = Field(default=20.0, ge=0, le=1_000_000)
    # Above this many documents the change list uses times and does not count removed ones.
    automation_max_seen_documents: int = Field(default=20_000, ge=1, le=1_000_000)
    automation_max_list_items: int = Field(default=20, ge=1, le=200)
    # Changed documents a topic automation reads per run, and passages it shows a model.
    automation_max_changed_documents: int = Field(default=50, ge=1, le=50)
    automation_summary_max_passages: int = Field(default=8, ge=1, le=20)
    # Similarity (0 to 1) from which a passage without the topic's words is looked at.
    automation_topic_min_similarity: float = Field(default=0.45, ge=0.0, le=1.0)
    automation_result_retention_days: int = Field(default=90, ge=1, le=3650)
    automation_run_retention_days: int = Field(default=180, ge=32, le=3650)
    automation_preview_retention_hours: int = Field(default=24, ge=1, le=720)
    # Paused automations nobody took over after their owner left.
    automation_orphan_retention_days: int = Field(default=90, ge=1, le=3650)
    # Several results within this time make one notice.
    automation_notice_group_minutes: int = Field(default=60, ge=0, le=1440)


def validate_automation_lease(settings: Any) -> None:
    """A run must end before its lease does, or a second worker could start it meanwhile."""
    if settings.automation_lease_seconds < settings.automation_run_timeout_seconds + 30:
        raise ValueError(
            "automation_lease_seconds must be at least 30 seconds longer than "
            "automation_run_timeout_seconds"
        )
