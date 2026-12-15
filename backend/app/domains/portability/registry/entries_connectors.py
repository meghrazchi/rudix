"""Portability registry entries: tenant data, connectors (R17-01)."""

from __future__ import annotations

from app.domains.portability.registry.model import (
    TableEntry,
    drop,
    redact,
    reissue,
    tenant,
)

CONNECTORS: tuple[TableEntry, ...] = (
    tenant(
        "api_keys",
        users=("created_by_id",),
        rules={
            "key_prefix": redact("key lookup prefix"),
            "key_hash": reissue("API key hash, needs_rotation"),
        },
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
        },
    ),
    tenant("bot_user_mappings", users=("created_by_user_id", "rudix_user_id")),
    tenant(
        "connector_connections",
        users=("created_by_user_id",),
        rules={
            "auth_config": redact("may carry provider auth settings"),
        },
    ),
    tenant(
        "connector_credentials",
        rules={
            "encrypted_payload": redact("connector credential, needs_reauth"),
            "encryption_key_id": redact("key id of dropped credential"),
            "secret_fingerprint": redact("credential fingerprint"),
            "scopes": drop("credential scopes"),
            "metadata": drop("credential metadata"),
        },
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
        },
    ),
    tenant("service_accounts", users=("created_by_id",)),
    tenant("webhook_deliveries"),
    tenant(
        "webhooks",
        users=("created_by_id",),
        rules={
            "secret_prefix": redact("secret hint"),
            "secret_hash": reissue("webhook secret, needs_rotation"),
        },
    ),
)
