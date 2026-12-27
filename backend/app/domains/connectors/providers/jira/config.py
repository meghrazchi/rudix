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
    MAX_HISTORY_MONTHS,
)
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

MAX_PROJECTS = 50
MAX_FILTER_LENGTH = 2000
_PROJECT_KEY = re.compile(r"[A-Z][A-Z0-9_]{0,254}")
_CLOUD_ID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}")
_ORDER_BY = re.compile(r"\border\s+by\b", re.IGNORECASE)
# The furthest a user's clock can be behind UTC.
_WESTMOST = timedelta(hours=12)


@dataclass(frozen=True)
class JiraSite:
    cloud_id: str
    url: str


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


def _host(url: object) -> str:
    text = str(url or "").strip()
    try:
        return (urlsplit(text if "//" in text else f"//{text}").hostname or "").lower()
    except ValueError:
        return ""


def choose_site(credential: dict[str, Any]) -> JiraSite:
    """The Jira site to read. Several sites and no choice is an error, never a guess."""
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
    wanted = str(credential.get("jira_site") or "").strip()
    if wanted:
        matches = [site for site in sites.values() if _host(site.url) == _host(wanted)]
        if len(matches) != 1:
            raise ConnectorContentError(
                "The chosen Jira site was not approved at sign-in. Check the setting 'Jira site'."
            )
        return matches[0]
    if len(sites) > 1:
        raise ConnectorContentError(
            "This sign-in covers several Jira sites. Set 'Jira site' to the address of one."
        )
    return next(iter(sites.values()))


def _project_keys(raw: object) -> tuple[str, ...]:
    values = raw if isinstance(raw, list) else []
    keys = {str(value).strip().upper() for value in values if str(value).strip()}
    if not keys:
        raise ConnectorContentError("Choose at least one Jira project.")
    if len(keys) > MAX_PROJECTS:
        raise ConnectorContentError(f"At most {MAX_PROJECTS} Jira projects per connection.")
    if any(_PROJECT_KEY.fullmatch(key) is None for key in keys):
        raise ConnectorContentError("A Jira project key is not valid.")
    return tuple(sorted(keys))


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
        "The JQL filter is not valid. Check its brackets and quotes, and leave out ORDER BY."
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
    keys = [provider_source_id] if provider_source_id else credential.get("project_keys")
    return SyncSettings(
        site=choose_site(credential),
        project_keys=_project_keys(keys),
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
        if ids
    ]
    query = f"({' OR '.join(parts)})"
    if jql_filter:
        query = f"{query} AND ({jql_filter})"
    # An order that does not change while issues are edited during the sync.
    return f"{query} ORDER BY created ASC, key ASC"
