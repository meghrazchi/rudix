"""Portability registry entries: tenant data, connectors (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    Policy,
    TableEntry,
    drop,
    redact,
    reissue,
    tenant,
)

_REVOKED = {"status": "revoked"}
_DISABLED = {"status": "disabled"}

CONNECTORS: tuple[TableEntry, ...] = (
    tenant(
        "api_keys",
        users=("created_by_id",),
        rules={
            "key_prefix": redact("key lookup prefix"),
            "key_hash": reissue("API key hash, needs_rotation"),
            "last_used_ip": drop("source address of the old environment"),
        },
        status_override=_REVOKED,
    ),
    tenant(
        "bot_installations",
        users=("installed_by_user_id",),
        rules={
            "encrypted_bot_token": drop("bot credential, needs_reauth"),
            "bot_token_key_id": drop("bot credential, needs_reauth"),
            "bot_token_algorithm": drop("bot credential, needs_reauth"),
            "bot_token_fingerprint": drop("bot credential, needs_reauth"),
            "bot_token_scopes": drop("bot credential, needs_reauth"),
            "bot_token_expires_at": drop("bot credential, needs_reauth"),
            "config": drop("may reference environment-specific auth"),
        },
        status_override=_DISABLED,
    ),
    tenant("bot_user_mappings", users=("created_by_user_id", "rudix_user_id")),
    tenant(
        "connector_account_links",
        users=("user_id",),
        policy=Policy.SKIP,
        note="a member's own proof by signing in at the source; it is made again after a move",
    ),
    tenant(
        "connector_connections",
        users=("created_by_user_id",),
        rules={
            "auth_config": redact("may carry provider auth settings"),
            "sync_cursor": drop("provider cursor, the first sync is a full sync"),
        },
    ),
    tenant(
        "connector_credentials",
        rules={
            "encrypted_payload": redact("connector credential, needs_reauth"),
            "encryption_key_id": redact("key id of dropped credential"),
            "secret_fingerprint": reissue("credential fingerprint, fresh value on import"),
            "scopes": drop("credential scopes"),
            "metadata": drop("credential metadata"),
        },
        status_override={"status": "revoked", "is_current": False},
    ),
    tenant("connector_permission_reviews", users=("reviewed_by_user_id",)),
    tenant("connector_sync_conflicts", users=("resolved_by_user_id",)),
    tenant("connector_sync_jobs"),
    tenant("connector_sync_runs"),
    tenant(
        "service_account_tokens",
        users=("created_by_id",),
        rules={
            "token_prefix": redact("token lookup prefix"),
            "token_hash": reissue("service token hash, needs_rotation"),
            "last_used_ip": drop("source address of the old environment"),
        },
        status_override=_REVOKED,
    ),
    tenant("service_accounts", users=("created_by_id",)),
    tenant(
        "webhook_deliveries",
        rules={"payload": drop("event body may carry customer data and signed URLs")},
    ),
    tenant(
        "webhooks",
        users=("created_by_id",),
        rules={
            "secret_prefix": redact("secret hint"),
            "secret_hash": reissue("webhook secret, needs_rotation"),
            "encrypted_secret": drop("webhook secret, needs_rotation"),
            "encryption_key_id": drop("webhook secret, needs_rotation"),
            "encryption_algorithm": drop("webhook secret, needs_rotation"),
            "secret_fingerprint": drop("webhook secret, needs_rotation"),
        },
        status_override=_DISABLED,
    ),
)
