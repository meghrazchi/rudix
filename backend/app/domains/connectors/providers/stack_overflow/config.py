"""The address, the token and the settings of one connection, checked before any request.

Accepted addresses: a Basic or Business team (``stackoverflowteams.com/c/<team>``), an
Enterprise site on ``stackenterprise.co`` or on a domain of its own, and a private team of such
a site (``.../c/<team>``). The public Stack Exchange sites are refused.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.core.egress_guard import EgressBlockedError, check_url_syntax
from app.domains.connectors.providers.stack_overflow.registration import TOKEN_PATTERN
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

CLOUD_API_HOST = "api.stackoverflowteams.com"
CLOUD_WEB_HOST = "stackoverflowteams.com"
# ``stackoverflow.com/c/<team>`` is the older address of a team.
_TEAM_HOSTS = frozenset({CLOUD_WEB_HOST, "stackoverflow.com"})
_PUBLIC_DOMAINS = (
    "stackoverflow.com",
    "stackexchange.com",
    "superuser.com",
    "serverfault.com",
    "askubuntu.com",
    "stackapps.com",
    "mathoverflow.net",
)
_ENTERPRISE_DOMAIN = "stackenterprise.co"
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SLUG = r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}"
_HOST = rf"(?:{_LABEL}\.)+[a-z][a-z0-9-]{{0,61}}[a-z0-9]"
_BAD = "Enter the address of your team, such as https://stackoverflowteams.com/c/your-team."


@dataclass(frozen=True)
class Account:
    """Where one connection reads, and with which token."""

    api_host: str
    api_path: str
    web_root: str
    # A domain the customer owns: its address is resolved and checked before the token goes.
    custom_host: bool
    token: str = field(repr=False)

    @property
    def scope(self) -> str:
        return f"{self.api_host}{self.api_path}"


@dataclass(frozen=True)
class Settings:
    account: Account
    include_articles: bool
    include_collections: bool


def _refuse(message: str = _BAD) -> ConnectorPermissionError:
    return ConnectorPermissionError(message)


def _is_public_site(host: str) -> bool:
    return any(host == domain or host.endswith(f".{domain}") for domain in _PUBLIC_DOMAINS)


def parse_address(address: str, token: str) -> Account:
    try:
        parsed = urlsplit(address.strip())
        port = parsed.port
    except ValueError as exc:
        raise _refuse() from exc
    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or re.fullmatch(_HOST, host) is None
    ):
        raise _refuse()
    path = parsed.path.rstrip("/")
    team = re.fullmatch(rf"/c/({_SLUG})", path)
    if host == CLOUD_API_HOST:
        team = re.fullmatch(rf"/v3/teams/({_SLUG})", path)
    if host == CLOUD_API_HOST or (host in _TEAM_HOSTS and team):
        if team is None:
            raise _refuse()
        slug = team.group(1)
        web_root = f"https://{CLOUD_WEB_HOST}/c/{slug}"
        return Account(CLOUD_API_HOST, f"/v3/teams/{slug}", web_root, False, token)
    if _is_public_site(host):
        raise _refuse("Public Stack Exchange sites cannot be connected, only your own team.")
    if host == CLOUD_WEB_HOST or host.endswith(f".{CLOUD_WEB_HOST}"):
        raise _refuse()
    if path and team is None:
        raise _refuse()
    custom = not host.endswith(f".{_ENTERPRISE_DOMAIN}")
    if custom:
        if host == _ENTERPRISE_DOMAIN:
            raise _refuse()
        try:
            check_url_syntax(f"https://{host}/", target="webhook", require_https=True)
        except EgressBlockedError as exc:
            raise _refuse("The address of the site must be a public host.") from exc
    elif re.fullmatch(rf"{_LABEL}\.{re.escape(_ENTERPRISE_DOMAIN)}", host) is None:
        raise _refuse()
    api_path = f"/api/v3/teams/{team.group(1)}" if team else "/api/v3"
    return Account(host, api_path, f"https://{host}{path}", custom, token)


def parse_account(credential: Mapping[str, Any]) -> Account:
    given = credential.get("service_account_json")
    values: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    token = str(values.get("token") or "")
    if re.fullmatch(TOKEN_PATTERN, token) is None:
        raise ConnectorAuthError("The Stack Overflow access token is missing or not valid.")
    return parse_address(str(values.get("address") or ""), token)


def _flag(credential: Mapping[str, Any], name: str) -> bool:
    value = credential.get(name)
    if value is None:
        return True
    if not isinstance(value, bool):
        raise ConnectorPermissionError(f"The setting '{name}' must be on or off.")
    return value


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    return Settings(
        account=parse_account(credential),
        include_articles=_flag(credential, "include_articles"),
        include_collections=_flag(credential, "include_collections"),
    )
