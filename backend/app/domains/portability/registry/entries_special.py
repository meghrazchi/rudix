"""Portability registry entries: identity, instance and ephemeral tables (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    MembershipVia,
    Policy,
    TableEntry,
    drop,
    ephemeral,
    identity,
    instance,
    object_ref,
    redact,
    reissue,
    target_org,
)

SPECIAL: tuple[TableEntry, ...] = (
    identity(
        "users",
        rules={
            "hashed_password": drop("passwords are never exported"),
            "password_state": drop("derived from the dropped password"),
            "password_changed_at": drop("derived from the dropped password"),
            "avatar_url": object_ref(),
            "organization_id": target_org(),
            "external_auth_id": reissue("bound to the source identity provider"),
            "scim_external_id": drop("bound to the source identity provider"),
            "failed_login_attempts": drop("ephemeral lockout state"),
            "account_locked_at": drop("ephemeral lockout state"),
            "account_locked_until": drop("ephemeral lockout state"),
            "email_verified_at": drop("the address is verified again in the new environment"),
        },
        via=MembershipVia("organization_members", "user_id"),
        status_override={"provisioned_by": "manual"},
        note="only members of the exported organization travel; preferences_json is exported",
    ),
    identity("organization_members", users=("user_id",)),
    identity(
        "user_mfa_factors",
        policy=Policy.SKIP,
        users=("user_id",),
        rules={
            "secret_key_id": redact("MFA key id"),
            "secret_algorithm": redact("MFA algorithm"),
            "encrypted_secret": redact("MFA secret, never exported"),
        },
    ),
    identity(
        "user_mfa_recovery_codes",
        policy=Policy.SKIP,
        users=("user_id",),
        rules={
            "code_hash": reissue("recovery code hash"),
        },
    ),
    instance("billing_plans", policy=Policy.REFERENCE_ONLY),
    instance("connector_providers", policy=Policy.REFERENCE_ONLY),
    instance("role_permissions", policy=Policy.REFERENCE_ONLY, users=("created_by_user_id",)),
    instance("feature_permissions", policy=Policy.REFERENCE_ONLY, users=("created_by_user_id",)),
    instance("vector_index_generations", policy=Policy.REFERENCE_ONLY),
    instance("billing_customers"),
    instance("billing_subscriptions"),
    instance("billing_invoices"),
    instance("billing_webhook_events"),
    instance("contact_submissions"),
    instance("vector_index_generation_documents"),
    ephemeral(
        "auth_refresh_sessions",
        users=("user_id",),
        rules={
            "refresh_token_hash": reissue("refresh token"),
            "refresh_token_jti": reissue("refresh token id"),
        },
    ),
    ephemeral(
        "auth_one_time_tokens",
        users=("user_id",),
        rules={
            "token_hash": reissue("one-time token"),
        },
    ),
    ephemeral(
        "connector_oauth_states",
        users=("created_by_user_id",),
        rules={
            "state_hash": reissue("OAuth state"),
        },
    ),
    ephemeral("outbox_messages"),
    ephemeral("failed_jobs"),
    ephemeral("failed_job_audit_logs", users=("performed_by_id",)),
    ephemeral(
        "workspace_portability_jobs",
        users=("created_by_user_id",),
        rules={"archive_object_key": drop("storage address of a job archive, never exported")},
    ),
    ephemeral(
        "organization_invitations",
        users=("accepted_by_user_id", "invited_by_user_id", "revoked_by_user_id"),
        rules={
            "token_hash": reissue("invitation token"),
        },
    ),
)
