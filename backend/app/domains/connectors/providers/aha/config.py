"""The token and settings of one connection, checked before they reach a request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.aha.registration import (
    MAX_WORKSPACES,
    SUBDOMAIN_PATTERN,
    WORKSPACE_PATTERN,
)
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)


@dataclass(frozen=True)
class Account:
    subdomain: str
    token: str = field(repr=False)

    @property
    def site(self) -> str:
        return f"https://{self.subdomain}.aha.io"


@dataclass(frozen=True)
class Settings:
    account: Account
    workspaces: tuple[str, ...]
    documents: bool
    ideas: bool

    @property
    def kinds(self) -> tuple[str, ...]:
        chosen = ["release", "initiative", "goal", "epic", "feature"]
        chosen += ["page"] if self.documents else []
        chosen += ["idea"] if self.ideas else []
        return tuple(chosen)

    def digest(self) -> str:
        """Changes when the account or what is synced changes."""
        return hash_dict([self.account.subdomain, self.workspaces, self.kinds])[:16]


def parse_account(credential: Mapping[str, Any]) -> Account:
    token = credential.get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise ConnectorAuthError("Aha! is not signed in. Connect again.")
    subdomain = credential.get("subdomain")
    if not isinstance(subdomain, str) or re.fullmatch(SUBDOMAIN_PATTERN, subdomain) is None:
        raise ConnectorPermissionError("Enter the Aha! account address, such as acme.")
    return Account(subdomain, token.strip())


def _workspaces(raw: object) -> tuple[str, ...]:
    values = raw if isinstance(raw, list) else []
    if not values:
        raise ConnectorPermissionError("Choose at least one Aha! workspace.")
    if len(values) > MAX_WORKSPACES:
        raise ConnectorPermissionError(f"Choose at most {MAX_WORKSPACES} Aha! workspaces.")
    if not all(isinstance(v, str) and re.fullmatch(WORKSPACE_PATTERN, v) for v in values):
        raise ConnectorPermissionError("A chosen Aha! workspace is not valid. Choose it again.")
    return tuple(sorted(set(values)))


def _flag(credential: Mapping[str, Any], name: str, default: bool) -> bool:
    value = credential.get(name)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConnectorPermissionError(f"The Aha! setting '{name}' must be on or off.")
    return value


def parse_settings(
    credential: Mapping[str, Any], provider_source_id: str | None = None
) -> Settings:
    account = parse_account(credential)
    chosen = [provider_source_id] if provider_source_id else credential.get("workspaces")
    return Settings(
        account=account,
        workspaces=_workspaces(chosen),
        documents=_flag(credential, "include_documents", True),
        ideas=_flag(credential, "include_ideas", False),
    )
