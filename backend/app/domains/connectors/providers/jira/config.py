"""The connection's settings, the chosen site, and the JQL built from them. No I/O."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from app.domains.connectors.providers.jira.registration import (
    DEFAULT_HISTORY_MONTHS,
    MAX_FILTER_LENGTH,
    MAX_HISTORY_MONTHS,
    MAX_PROJECTS,
)
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

# "acme.atlassian.net/ABC" as the list of choices gives it, or "ABC" when there is one site.
_PROJECT = re.compile(r"(?:([a-z0-9][a-z0-9.-]{0,252})/)?([A-Za-z][A-Za-z0-9_]{0,254})")
_CLOUD_ID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
_ORDER_BY = re.compile(r"\border\s+by\b", re.IGNORECASE)
# The furthest a user's clock can be behind UTC.
_WESTMOST = timedelta(hours=12)


@dataclass(frozen=True)
class JiraSite:
    cloud_id: str
    url: str

    @property
    def host(self) -> str:
        return _host(self.url)


@dataclass(frozen=True)
class SyncSettings:
    site: JiraSite
    project_keys: tuple[str, ...]
    jql_filter: str
    include_attachments: bool
    history_months: int

    def digest(self) -> str:
        """Changes when an admin changes what is synced."""
        return hash_dict(
            [
                self.site.cloud_id,
                sorted(self.project_keys),
                self.jql_filter,
                self.include_attachments,
                self.history_months,
            ]
        )[:16]


def _host(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def approved_sites(credential: dict[str, Any]) -> list[JiraSite]:
    """The Jira sites the signed-in person approved, in a stable order."""
    resources = credential.get("accessible_resources")
    sites: dict[str, JiraSite] = {}
    for resource in resources if isinstance(resources, list) else []:
        if not isinstance(resource, dict):
            continue
        cloud_id, url = str(resource.get("id") or ""), str(resource.get("url") or "").rstrip("/")
        # The list also names sites where only another Atlassian product was approved.
        if "read:jira-work" not in (resource.get("scopes") or []):
            continue
        if _CLOUD_ID.fullmatch(cloud_id) and url.startswith("https://") and _host(url):
            sites[cloud_id] = JiraSite(cloud_id=cloud_id, url=url)
    if not sites:
        raise ConnectorAuthError("No Jira site was approved at sign-in. Connect Jira again.")
    return sorted(sites.values(), key=lambda site: site.host)


def chosen_projects(
    credential: dict[str, Any], provider_source_id: str | None = None
) -> tuple[JiraSite, tuple[str, ...]]:
    """The chosen projects and their site. An unclear site is an error, never a guess."""
    raw = [provider_source_id] if provider_source_id else credential.get("project_keys")
    chosen = [str(value).strip() for value in raw] if isinstance(raw, list) else []
    matches = [_PROJECT.fullmatch(value) for value in chosen if value]
    if not matches:
        raise ConnectorContentError("Choose at least one Jira project.")
    if len(matches) > MAX_PROJECTS:
        raise ConnectorContentError(f"At most {MAX_PROJECTS} Jira projects per connection.")
    hosts: set[str] = set()
    keys: set[str] = set()
    for match in matches:
        if match is None:
            raise ConnectorContentError("A chosen Jira project is not valid.")
        keys.add(match[2].upper())
        hosts.add(match[1] or "")
    sites = [site for site in approved_sites(credential) if hosts <= {"", site.host}]
    if len(hosts - {""}) > 1:
        raise ConnectorContentError(
            "The chosen projects are on several Jira sites. Connect each site on its own."
        )
    if len(sites) != 1:
        raise ConnectorContentError(
            "The site of the Jira projects is not clear. Choose them again."
        )
    return sites[0], tuple(sorted(keys))


def _history_months(raw: object) -> int:
    if raw is None or raw == "":
        return DEFAULT_HISTORY_MONTHS
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError(f"History must be 1 to {MAX_HISTORY_MONTHS} months.")
    return raw


def check_filter(raw: object) -> str:
    """The extra filter, refused when it could close the bracket that is put around it."""
    text = str(raw or "").strip()
    invalid = ConnectorContentError(
        "The Jira search is not valid. Check its brackets and quotes, and leave out ORDER BY."
    )
    if len(text) > MAX_FILTER_LENGTH or any(ord(char) < 32 for char in text):
        raise invalid
    depth, quote, escaped, plain = 0, "", False, []
    for char in text:
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in "\"'":
            quote = char
            plain.append(" ")
            continue
        if char == "\\":
            raise invalid
        depth += (char == "(") - (char == ")")
        if depth < 0:
            raise invalid
        plain.append(char)
    if quote or depth or _ORDER_BY.search("".join(plain)):
        raise invalid
    return text


def read_settings(credential: dict[str, Any], provider_source_id: str | None) -> SyncSettings:
    site, keys = chosen_projects(credential, provider_source_id)
    return SyncSettings(
        site=site,
        project_keys=keys,
        jql_filter=check_filter(credential.get("jql_filter")),
        include_attachments=credential.get("include_attachments") is True,
        history_months=_history_months(credential.get("history_months")),
    )


def jql_time(moment: datetime, time_zone: str | None) -> str:
    """``moment`` as a JQL literal that Jira never reads as a later time.

    Jira reads the literal in the signed-in person's time zone, to the minute. Without a known
    zone the literal is moved back by the largest possible difference.
    """
    try:
        zone = ZoneInfo(time_zone or "")
    except (ValueError, OSError, KeyError):
        local = moment.astimezone(UTC) - _WESTMOST
    else:
        local = moment.astimezone(zone)
        if local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset():
            # The clock goes back: this hour exists twice, the one before it only once.
            local -= timedelta(hours=1)
    return local.strftime("%Y-%m-%d %H:%M")


def build_jql(windows: dict[str, list[str]], jql_filter: str) -> str:
    """``windows`` maps a time literal to the ids of the projects read from that time on."""
    parts = [
        f'(project in ({", ".join(sorted(ids))}) AND updated >= "{since}")'
        for since, ids in sorted(windows.items())
    ]
    query = f"({' OR '.join(parts)})"
    if jql_filter:
        query = f"{query} AND ({jql_filter})"
    # An order that does not change while issues are edited during the sync.
    return f"{query} ORDER BY created ASC, key ASC"
