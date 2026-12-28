"""The address and the settings of a connection, validated."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.core.egress_guard import EgressBlockedError, check_url_syntax
from app.domains.connectors.providers.web_pages.addresses import (
    canonical,
    host_name,
    path_of,
)
from app.domains.connectors.providers.web_pages.client import EGRESS_TARGET
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

DEFAULT_MAX_PAGES = 500
MAX_PAGES = 2000
_SITEMAP_ENDINGS = (".xml", ".xml.gz")


@dataclass(frozen=True)
class SiteConfig:
    # Canonical: https, the chosen host, no port.
    address: str
    host: str
    # Only this path and what is below it; "/" for the whole host.
    section: str
    max_pages: int

    @property
    def is_sitemap(self) -> bool:
        return self.address.lower().endswith(_SITEMAP_ENDINGS)

    def at(self, path: str) -> str:
        return f"https://{self.host}{path}"

    def covers(self, address: str) -> bool:
        """On the chosen host and in the chosen section."""
        if not address.startswith(self.at("/")):
            return False
        path = path_of(address).partition("?")[0]
        folder = self.section.rstrip("/")
        return path in (folder, self.section) or path.startswith(f"{folder}/")

    def fingerprint(self) -> str:
        material = json.dumps([self.address, self.section, self.max_pages])
        return hashlib.sha256(material.encode()).hexdigest()[:16]


def parse_config(credential: dict[str, Any]) -> SiteConfig:
    account = credential.get("service_account_json")
    typed = account.get("address") if isinstance(account, dict) else None
    if not isinstance(typed, str) or not typed.strip():
        raise ConnectorAuthError("No website is connected; connect again with its address")
    address, host = _address(typed.strip())
    try:
        max_pages = int(credential.get("max_pages") or DEFAULT_MAX_PAGES)
    except (TypeError, ValueError):
        raise ConnectorPermissionError("The largest number of pages is not a number") from None
    config = SiteConfig(address, host, "/", min(max(max_pages, 1), MAX_PAGES))
    chosen = credential.get("section")
    if chosen is not None and not isinstance(chosen, str):
        raise ConnectorPermissionError("The section of the website is not a valid path")
    section = _section(chosen.strip(), config) if chosen and chosen.strip() else _own(config)
    return SiteConfig(address, host, section, config.max_pages)


def _address(typed: str) -> tuple[str, str]:
    if "://" not in typed:
        typed = f"https://{typed}"
    if not typed.lower().startswith("https://"):
        raise ConnectorPermissionError("The address of the website must begin with https://")
    try:
        check_url_syntax(typed, target=EGRESS_TARGET, require_https=True)
        parts = urlsplit(typed)
        host = host_name(parts.hostname or "")
    except (EgressBlockedError, ValueError):
        raise ConnectorPermissionError(
            "This is not the address of a public website; no other name, port, or password "
            "may be in it"
        ) from None
    address = canonical(typed, base=typed, host=host) if host else None
    if host is None or address is None:
        raise ConnectorPermissionError(
            "This is not an address Rudix can read; use one like https://www.example.com"
        )
    return address, host


def _section(chosen: str, config: SiteConfig) -> str:
    address = None
    if not any(mark in chosen for mark in ("?", "#", "://")):
        path = "/" + chosen.lstrip("/")
        address = canonical(config.at(path), base=config.address, host=config.host)
    if address is None:
        raise ConnectorPermissionError(
            "The section of the website is not a valid path; use one like /docs"
        )
    return path_of(address)


def _own(config: SiteConfig) -> str:
    """The section an address stands for: ``/docs`` for itself and below, ``/docs/index.html``
    for its folder. A sitemap stands for the whole host."""
    if config.is_sitemap:
        return "/"
    path = path_of(config.address).partition("?")[0]
    folder, _, name = path.rpartition("/")
    return f"{folder}/" if "." in name else path
