"""The forum address, the key and the chosen categories, checked before any request."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.core.egress_guard import EgressBlockedError, check_url_syntax
from app.domains.connectors.providers.discourse.registration import (
    API_KEY_PATTERN,
    CATEGORY_PATTERN,
    MAX_CATEGORIES,
    USERNAME_PATTERN,
)
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# A name, or an IPv4 address; the address check refuses the ones that are not public.
_HOST = rf"(?:(?:{_LABEL}\.)+[a-z][a-z0-9-]{{0,61}}[a-z0-9]|(?:[0-9]{{1,3}}\.){{3}}[0-9]{{1,3}})"
_PATH = r"(?:/[A-Za-z0-9_-]{1,60}){0,3}"
_BAD = "Enter the address of your forum, such as https://forum.example.com."


@dataclass(frozen=True)
class Account:
    """Where one connection reads, and with which key."""

    host: str
    path: str
    username: str
    api_key: str = field(repr=False)

    @property
    def web_root(self) -> str:
        return f"https://{self.host}{self.path}"

    @property
    def site(self) -> str:
        """Names the forum in ids, so nothing of another forum is ever taken for this one."""
        return hash_text(f"{self.host}{self.path}".lower())[:12]


@dataclass(frozen=True)
class Settings:
    account: Account
    categories: tuple[int, ...]


def parse_account(credential: Mapping[str, Any]) -> Account:
    given = credential.get("service_account_json")
    values: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
    api_key = str(values.get("api_key") or "")
    username = str(values.get("api_username") or "")
    if re.fullmatch(API_KEY_PATTERN, api_key) is None:
        raise ConnectorAuthError("The Discourse API key is missing or not valid.")
    if re.fullmatch(USERNAME_PATTERN, username) is None:
        raise ConnectorAuthError("The Discourse API username is missing or not valid.")
    try:
        parsed = urlsplit(str(values.get("address") or "").strip())
        port = parsed.port
    except ValueError as exc:
        raise ConnectorPermissionError(_BAD) from exc
    host = (parsed.hostname or "").lower()
    path = parsed.path.rstrip("/")
    if (
        parsed.scheme != "https"
        or port is not None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or re.fullmatch(_HOST, host) is None
        or re.fullmatch(_PATH, path) is None
    ):
        raise ConnectorPermissionError(_BAD)
    try:
        check_url_syntax(f"https://{host}/", target="webhook", require_https=True)
    except EgressBlockedError as exc:
        raise ConnectorPermissionError("The address of the forum must be a public host.") from exc
    return Account(host, path, username, api_key)


def parse_settings(credential: Mapping[str, Any], source_id: str | None = None) -> Settings:
    """A bad value fails the run: dropping it would change what is synced without a word."""
    chosen = [source_id] if source_id else credential.get("category_ids") or []
    if not isinstance(chosen, list) or not all(
        isinstance(value, str) and re.fullmatch(CATEGORY_PATTERN, value) for value in chosen
    ):
        raise ConnectorPermissionError("The chosen Discourse categories are not valid.")
    if not chosen:
        raise ConnectorPermissionError("Choose at least one Discourse category to sync.")
    if len(chosen) > MAX_CATEGORIES:
        raise ConnectorPermissionError(f"Choose at most {MAX_CATEGORIES} Discourse categories.")
    categories = tuple(sorted({int(value) for value in chosen}))
    return Settings(parse_account(credential), categories)
