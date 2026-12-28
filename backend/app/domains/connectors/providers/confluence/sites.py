"""Which Confluence site a connection reads, and which of its spaces. No I/O.

A choice from the list names its site ("acme.atlassian.net/DOC"). A key without a site, as typed
in by an admin earlier, belongs to the site that was stored at the sign-in (``cloud_id``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.providers.confluence.client import API_ROOT
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

_CLOUD_ID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
_NEEDED = "read:confluence-content.all"


@dataclass(frozen=True)
class Site:
    cloud_id: str
    url: str

    @property
    def host(self) -> str:
        return host_of(self.url)


@dataclass(frozen=True)
class Choice:
    site: Site
    # None: every space the account can open.
    space_keys: list[str] | None
    # The choice itself names the site.
    names_site: bool = False


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def approved_sites(credential: dict[str, Any]) -> list[Site]:
    """The Confluence sites the signed-in person approved, in a stable order."""
    resources = credential.get("accessible_resources")
    sites: dict[str, Site] = {}
    for resource in resources if isinstance(resources, list) else []:
        if not isinstance(resource, dict):
            continue
        cloud_id, url = str(resource.get("id") or ""), str(resource.get("url") or "").rstrip("/")
        # The list also names sites where only another Atlassian product was approved.
        if _NEEDED not in (resource.get("scopes") or []):
            continue
        if _CLOUD_ID.fullmatch(cloud_id) and url.startswith("https://") and host_of(url):
            sites[cloud_id] = Site(cloud_id, url)
    if not sites:
        raise ConnectorAuthError(
            "No Confluence site was approved at sign-in. Connect Confluence again."
        )
    return sorted(sites.values(), key=lambda site: site.host)


def read_choice(credential: dict[str, Any], stored: Site, keys: list[str] | None) -> Choice:
    """The site and the space keys. An unclear site is an error, never a guess."""
    named = [key.partition("/") for key in keys or [] if "/" in key]
    if not keys or not named:
        return Choice(stored, keys)
    hosts = {host.lower() for host, _, _ in named}
    if len(named) != len(keys):
        # Keys without a site belong to the stored one.
        hosts.add(stored.host)
    if len(hosts) > 1:
        raise ConnectorContentError(
            "The chosen spaces are on several Confluence sites. Connect each site on its own."
        )
    site = next((site for site in approved_sites(credential) if {site.host} == hosts), None)
    plain = [key.partition("/")[2] or key for key in keys]
    if site is None or any(key.endswith("/") or "/" in key for key in plain):
        raise ConnectorContentError(
            "A chosen space is not on a Confluence site of this sign-in. Choose the spaces again."
        )
    return Choice(site, plain, names_site=True)


async def _require_cloud_id(credential: dict[str, Any]) -> str:
    cloud_id = (credential.get("cloud_id") or "").strip()
    if not cloud_id:
        raise ConnectorAuthError(
            "Confluence credential is missing 'cloud_id'. Re-authorize the connection."
        )
    return cloud_id


def _site_url_for_display(credential: dict[str, Any], cloud_id: str) -> str:
    """Return a site URL suitable for building human-readable page links."""
    site_url = (credential.get("site_url") or "").strip().rstrip("/")
    if site_url:
        return site_url
    return f"{API_ROOT}/{cloud_id}"


def _resolve_space_keys(
    provider_source_id: str | None,
    credential: dict[str, Any],
) -> list[str] | None:
    """Resolve which Confluence space keys to sync.

    Priority: provider_source_id (per-source sync) > credential.space_keys > None (all).
    """
    if provider_source_id:
        return [provider_source_id]
    keys = credential.get("space_keys")
    if isinstance(keys, list) and keys:
        return [str(k).strip() for k in keys if str(k).strip()]
    return None


def _choice(credential: dict[str, Any], cloud_id: str, provider_source_id: str | None) -> Choice:
    stored = Site(cloud_id, _site_url_for_display(credential, cloud_id))
    return read_choice(credential, stored, _resolve_space_keys(provider_source_id, credential))
