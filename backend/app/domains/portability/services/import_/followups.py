"""Actions the owner must take after an import (R17-06, shown in the report and the wizard).

Secrets never travel (D12), so imported rows that hold or depend on one arrive unusable and the
owner has to renew them. The table lists the tables whose rows trigger each action.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from app.domains.portability.services.import_.schemas import FollowUp

FOLLOW_UP_TABLES: Final[tuple[tuple[str, str, tuple[str, ...]], ...]] = (
    ("rotate_api_keys", "API keys were imported as revoked. Create new keys.", ("api_keys",)),
    (
        "recreate_service_tokens",
        "Service account tokens were imported as revoked. Create new tokens.",
        ("service_account_tokens",),
    ),
    (
        "reconnect_connectors",
        "Connectors need their credentials again. Reconnect each connector.",
        ("connector_connections", "connector_credentials"),
    ),
    (
        "reenter_model_keys",
        "Model provider keys were not exported. Enter them again.",
        ("org_provider_credentials", "org_observability_settings"),
    ),
    (
        "reverify_domains",
        "Domain verification must be repeated on this instance.",
        ("org_domain_verifications",),
    ),
    (
        "reenable_sso",
        "Single sign-on and SCIM were imported disabled. Set them up and enable them again.",
        ("org_sso_configs", "org_scim_configs"),
    ),
    (
        "recreate_webhook_secrets",
        "Webhooks were imported disabled and need new signing secrets.",
        ("webhooks",),
    ),
    (
        "reinstall_bots",
        "Bot installations were imported disabled. Install them again.",
        ("bot_installations",),
    ),
    (
        "reshare_links",
        "Share links get new tokens. Share the answers and chats again.",
        ("answer_shares", "chat_shares", "agent_trace_share_tokens"),
    ),
)


def build_follow_ups(rows: Mapping[str, int], new_users: int) -> list[FollowUp]:
    result = []
    for code, message, tables in FOLLOW_UP_TABLES:
        count = sum(rows.get(table, 0) for table in tables)
        if count:
            result.append(FollowUp(code=code, message=message, count=count))
    if new_users:
        result.append(
            FollowUp(
                code="set_passwords",
                message="New members have no password. Send each of them a set-password email.",
                count=new_users,
            )
        )
    return result
