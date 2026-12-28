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


# v100-B1
# A stored MFA secret could not be used (key id mismatch, decryption failure, no key): the
# request answers 503 ``mfa_unavailable``. ``reason`` is a fixed set (``MFA_SECRET_REASONS``).
AUTH_MFA_SECRET_ERRORS_TOTAL = Counter(
    "rudix_auth_mfa_secret_errors_total",
    "MFA secret errors (key id mismatch, decryption failure, missing key) by operation and reason",
    ["operation", "reason"],
    registry=registry,
)
MfaSecretOperation = Literal["enrol", "confirm", "verify", "recovery_codes"]


def record_mfa_secret_error(operation: MfaSecretOperation, reason: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        AUTH_MFA_SECRET_ERRORS_TOTAL.labels(operation=operation, reason=reason).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_mfa_secret_error_failed: %s", exc)


# v090-A3
# SAML sign-in and SCIM provisioning (R09-10). ``reason`` is a fixed validation code (see
# ``SSO_REASONS``); any other value is recorded as ``other`` so labels stay bounded.
# rate_limited (1.0.0, B1): an initiate call refused by the per-IP or per-organisation limit.
SsoResult = Literal["success", "rejected", "misconfigured", "rate_limited"]
SSO_REASONS: frozenset[str] = frozenset(
    {
        "ok",
        "saml_missing",
        "saml_too_large",
        "saml_malformed",
        "saml_not_a_response",
        "saml_encrypted_unsupported",
        "saml_assertion_count",
        "saml_duplicate_id",
        "saml_status_not_success",
        "saml_signature_missing",
        "saml_signature_invalid",
        "saml_signature_algorithm",
        "saml_reference_invalid",
        "saml_transform_invalid",
        "saml_digest_mismatch",
        # 1.0.0 (B2): a signature outside the Response/Assertion, or a response signature
        # whose verified subtree does not hold the assertion in use.
        "saml_signature_unexpected",
        "saml_assertion_not_signed",
        "saml_certificate_invalid",
        "saml_issuer_mismatch",
        "saml_destination_mismatch",
        "saml_not_yet_valid",
        "saml_expired",
        "saml_audience_mismatch",
        "saml_recipient_mismatch",
        "saml_subject_confirmation_missing",
        "saml_in_response_to_mismatch",
        "saml_in_response_to_unknown",
        "saml_idp_initiated_disabled",
        "saml_replay",
        "saml_name_id_missing",
        "saml_email_missing",
        "sso_certificate_missing",
        "user_not_found",
        "user_inactive",
        "membership_missing",
        "initiate_ip_limit",
        "initiate_org_limit",
    }
)

AUTH_SSO_EVENTS_TOTAL = Counter(
    "rudix_auth_sso_events_total",
    "SAML sign-in attempts by result and validation reason",
    ["result", "reason"],
    registry=registry,
)

ScimOperation = Literal["list", "get", "create", "replace", "patch", "delete", "auth"]
ScimResult = Literal["success", "client_error", "conflict", "not_found", "unauthorized"]

SCIM_REQUESTS_TOTAL = Counter(
    "rudix_scim_requests_total",
    "SCIM provisioning requests by operation and result",
    ["operation", "result"],
    registry=registry,
)


def record_sso_event(result: SsoResult, reason: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        label = reason if reason in SSO_REASONS else "other"
        AUTH_SSO_EVENTS_TOTAL.labels(result=result, reason=label).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_sso_event_failed: %s", exc)


# v100-B2
# A foreign-identity SSO session refused outside its organisation or on an identity route.
SsoSessionScopeSurface = Literal["organization", "identity"]

AUTH_SSO_SESSION_SCOPE_REFUSALS_TOTAL = Counter(
    "rudix_auth_sso_session_scope_refusals_total",
    "Foreign-identity SSO sessions refused, by surface (organization or identity)",
    ["surface"],
    registry=registry,
)


def record_sso_session_scope_refusal(surface: SsoSessionScopeSurface) -> None:
    if not is_metrics_enabled():
        return
    try:
        AUTH_SSO_SESSION_SCOPE_REFUSALS_TOTAL.labels(surface=surface).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_sso_session_scope_refusal_failed: %s", exc)


# B2-13: an administrator action on an identity whose home is another organisation, refused.
TeamForeignIdentityAction = Literal["set_password", "deactivate", "reactivate"]

TEAM_FOREIGN_IDENTITY_REFUSALS_TOTAL = Counter(
    "rudix_team_foreign_identity_refusals_total",
    "Administrator actions refused on identities owned by another organisation, by action",
    ["action"],
    registry=registry,
)


def record_team_foreign_identity_refusal(action: TeamForeignIdentityAction) -> None:
    if not is_metrics_enabled():
        return
    try:
        TEAM_FOREIGN_IDENTITY_REFUSALS_TOTAL.labels(action=action).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_team_foreign_identity_refusal_failed: %s", exc)


def record_scim_request(operation: ScimOperation, result: ScimResult) -> None:
    if not is_metrics_enabled():
        return
    try:
        SCIM_REQUESTS_TOTAL.labels(operation=operation, result=result).inc()
    except Exception as exc:  # pragma: no cover - metrics must never break a request
        logger.debug("metrics.record_scim_request_failed: %s", exc)
