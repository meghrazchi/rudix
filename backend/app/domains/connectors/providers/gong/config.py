"""The connection's Gong settings and API address, checked before anything is sent."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 60
# ``us-12345.api.gong.io``: one label for the company, never another domain.
_API_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)?api\.gong\.io")
GONG_ID = re.compile(r"[0-9]{1,20}", re.ASCII)


@dataclass(frozen=True)
class GongSignIn:
    token: str = field(repr=False)
    base: str


def read_sign_in(credential: Mapping[str, Any]) -> GongSignIn:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Gong is not connected. Connect again.")
    return GongSignIn(token=token, base=api_base(credential.get("api_base_url")))


def api_base(value: Any) -> str:
    """``https://<host>`` of the company from the sign-in; the token goes nowhere else."""
    try:
        parts = urlsplit(str(value or "").strip())
        plain = parts.port is None and parts.username is None and parts.password is None
    except ValueError:
        parts, plain = urlsplit(""), False
    host = parts.hostname or ""
    if (
        not plain
        or parts.scheme != "https"
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or _API_HOST.fullmatch(host) is None
    ):
        raise ConnectorAuthError("Gong did not give a valid API address. Connect again.")
    return f"https://{host}"


@dataclass(frozen=True)
class GongConfig:
    workspace: str
    history_months: int


def parse_config(credential: Mapping[str, Any]) -> GongConfig:
    chosen = credential.get("workspaces")
    if not isinstance(chosen, list) or len(chosen) != 1:
        raise ConnectorPermissionError("Choose one Gong workspace.")
    if not isinstance(chosen[0], str) or GONG_ID.fullmatch(chosen[0]) is None:
        raise ConnectorPermissionError("The chosen Gong workspace is not valid.")
    months = credential.get("history_months")
    if months is None:
        months = DEFAULT_HISTORY_MONTHS
    if isinstance(months, bool) or not isinstance(months, int):
        raise ConnectorPermissionError("The Gong history must be a whole number of months.")
    if not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorPermissionError(
            f"The Gong history must be between 1 and {MAX_HISTORY_MONTHS} months."
        )
    return GongConfig(workspace=chosen[0], history_months=months)
