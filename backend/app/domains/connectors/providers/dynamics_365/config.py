"""The sign-in and the settings of one connection, checked before anything is sent."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.dynamics_365.registration import (
    CONTENT_CHOICES,
    DEFAULT_CONTENT,
    DEFAULT_HISTORY_MONTHS,
    ENVIRONMENT_HOST,
    GUID,
    SECRET_PATTERN,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

_ENVIRONMENT = re.compile(rf"(?:https://)?({ENVIRONMENT_HOST})/?")


@dataclass(frozen=True)
class SignIn:
    host: str
    tenant_id: str
    client_id: str
    client_secret: str = field(repr=False)

    @property
    def origin(self) -> str:
        return f"https://{self.host}"

    @property
    def fingerprint(self) -> str:
        """Tells two sign-ins apart without keeping the secret."""
        parts = [self.host, self.tenant_id, self.client_id, self.client_secret]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


@dataclass(frozen=True)
class Settings:
    sign_in: SignIn
    content: tuple[str, ...]
    include_notes: bool
    history_months: int
    trust_user_emails: bool

    @property
    def signature(self) -> str:
        """Changes when a pass would list other records."""
        parts = [self.sign_in.host, self.content, self.include_notes, self.history_months]
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def parse_sign_in(credential: Mapping[str, Any]) -> SignIn:
    given = credential.get("service_account_json")
    values: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    match = _ENVIRONMENT.fullmatch(str(values.get("environment") or ""))
    if match is None:
        raise ConnectorPermissionError(
            "The environment address must be a Dynamics 365 address such as "
            "acme.crm4.dynamics.com. National clouds other than GCC are not supported."
        )
    tenant_id, client_id = str(values.get("tenant_id") or ""), str(values.get("client_id") or "")
    if re.fullmatch(GUID, tenant_id) is None or re.fullmatch(GUID, client_id) is None:
        raise ConnectorAuthError("The tenant ID or the client ID is missing. Connect again.")
    secret = str(values.get("client_secret") or "")
    if re.fullmatch(SECRET_PATTERN, secret) is None:
        raise ConnectorAuthError("The client secret is missing or not valid. Connect again.")
    return SignIn(match[1].lower(), tenant_id.lower(), client_id.lower(), secret)


def _flag(credential: Mapping[str, Any], name: str, default: bool) -> bool:
    value = credential.get(name)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ConnectorPermissionError(f"The Dynamics 365 setting '{name}' must be on or off.")
    return value


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    content = credential.get("record_types")
    if content is None:
        content = list(DEFAULT_CONTENT)
    if (
        not isinstance(content, list)
        or not content
        or any(entry not in CONTENT_CHOICES for entry in content)
    ):
        raise ConnectorPermissionError("Choose at least one kind of Dynamics 365 record to sync.")
    months = credential.get("history_months")
    if months is None:
        months = DEFAULT_HISTORY_MONTHS
    if type(months) is not int or not 0 <= months <= 120:
        raise ConnectorPermissionError("Months of cases and opportunities must be from 0 to 120.")
    return Settings(
        sign_in=parse_sign_in(credential),
        content=tuple(name for name in CONTENT_CHOICES if name in content),
        include_notes=_flag(credential, "include_notes", True),
        history_months=months,
        trust_user_emails=_flag(credential, "trust_user_emails", False),
    )
