"""Prometheus metrics for account recovery and verification (0.9.0, A1; A2 extends it).

Registered on the shared registry and exported by ``GET /metrics``. Labels are fixed sets:
an event name and a result, never an email, user, organisation, or token value.
"""

from __future__ import annotations

import logging
from typing import Literal

from prometheus_client import Counter

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger("observability.metrics")

AccountEvent = Literal[
    "verification_requested",
    "verification_sent",
    "email_verified",
    "reset_requested",
    "reset_sent",
    "reset_completed",
    "token_rejected",
    "invitation_accepted",
]
# accepted: the request was taken; success: the step completed; skipped: nothing to do (unknown
# or ineligible account, worker-side cap); failure: the step failed (send error, policy,
# rate limit).
AccountEventResult = Literal["accepted", "success", "skipped", "failure"]

ACCOUNT_EVENTS: tuple[str, ...] = AccountEvent.__args__  # type: ignore[attr-defined]

AUTH_ACCOUNT_EVENTS_TOTAL = Counter(
    "rudix_auth_account_events_total",
    "Account verification, recovery, and invitation events by event and result",
    ["event", "result"],
    registry=registry,
)


def record_account_event(event: AccountEvent, result: AccountEventResult) -> None:
    if not is_metrics_enabled():
        return
    try:
        AUTH_ACCOUNT_EVENTS_TOTAL.labels(event=event, result=result).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_account_event_failed: %s", exc)


# v090-A2
# Multi-factor authentication and step-up (R09-02). ``policy_blocked``: a request, login, or
# refresh refused because the organisation requires MFA and the member has no factor.
MfaEvent = Literal[
    "enrolment_started",
    "enrolled",
    "challenge_issued",
    "verified",
    "recovery_code_used",
    "failed",
    "step_up",
    "reset_by_owner",
    "policy_blocked",
]
# success / failure for the step; blocked for a policy refusal.
MfaEventResult = Literal["success", "failure", "blocked"]

MFA_EVENTS: tuple[str, ...] = MfaEvent.__args__  # type: ignore[attr-defined]

AUTH_MFA_EVENTS_TOTAL = Counter(
    "rudix_auth_mfa_events_total",
    "Multi-factor authentication and step-up events by event and result",
    ["event", "result"],
    registry=registry,
)


def record_mfa_event(event: MfaEvent, result: MfaEventResult = "success") -> None:
    if not is_metrics_enabled():
        return
    try:
        AUTH_MFA_EVENTS_TOTAL.labels(event=event, result=result).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_mfa_event_failed: %s", exc)
