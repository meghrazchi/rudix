"""Members of the groups that exist only inside a SharePoint site.

Graph names such a group but not who is in it. SharePoint's own REST service does:
``/_api/web/sitegroups(<id>)/users``, with a token for the SharePoint host of the tenant. The
refresh token of the sign-in gives one when ``AllSites.Read`` is allowed for the app. Without
it, or when the account may not see the members, the group is left out and opens nothing.

A person counts by Entra object id only. SharePoint keeps the sign-in name of a deleted
account, and somebody else can have that name today.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from app.core.logging import get_logger
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.access import SITE_GROUP
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    GraphNotFoundError,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.people import (
    ENTRA_ID,
    READ_ERRORS,
    REFUSED,
    GraphPeople,
)
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import (
    OAuthLifecycleError,
    OAuthUnavailableError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_logger = get_logger("connectors.microsoft_sharepoint_onedrive")
_GROUP = re.compile(re.escape(SITE_GROUP) + r"([^:]+):([0-9]{1,10})")
_HOST = re.compile(r"([a-z0-9][a-z0-9-]{0,62})\.sharepoint\.com")
_USER_FIELDS = "LoginName,PrincipalType,AadObjectId,IsShareByEmailGuestUser"
_SIGN_IN_TIMEOUT = 30.0
_PERSON, _SECURITY_GROUP = 1, 4
_ENTRA = "urn:federation:microsoftonline"
# The whole of a Microsoft 365 or security group. Its owners alone end in "_o", and "everyone"
# has another form: neither is a group whose members can be listed.
_WHOLE_GROUP = re.compile(
    r"c:0(?:o\.c\|federateddirectoryclaimprovider|t\.c\|tenant)\|(" + ENTRA_ID.pattern + ")",
    re.IGNORECASE,
)


@dataclass
class _Site:
    """Where a library lives, and the token for that host."""

    host: str
    path: str
    token: str


@dataclass
class _Round:
    """What one call for a few groups already knows."""

    credential: dict[str, Any]
    graph_token: str
    tenant_hosts: frozenset[str] | None = None
    # A refusal is remembered too: it is the same for every group of the host or library.
    tokens: dict[str, str | Exception] = field(default_factory=dict)
    sites: dict[str, _Site | Exception] = field(default_factory=dict)


@dataclass
class _SiteGroup:
    people: set[str] = field(default_factory=set)
    groups: set[str] = field(default_factory=set)


class GraphSiteGroups(GraphPeople):
    async def _members_of(
        self, group_ids: Sequence[str], *, access_token: str, credential: dict[str, Any]
    ) -> list[GroupMembers]:
        """Members of Entra groups and of site groups; a group that is not read is left out."""
        at = _Round(credential=credential, graph_token=access_token)
        found: dict[str, _SiteGroup] = {}
        failed = refused = 0
        for group_id in group_ids:
            match = _GROUP.fullmatch(group_id)
            if match is None:
                continue
            try:
                found[group_id] = await self._site_group(at, match[1], match[2])
            except (*REFUSED, ConnectorAuthError):
                refused += 1
            except ConnectorRateLimitError:
                raise  # the sync waits as long as Microsoft asks
            except READ_ERRORS:
                failed += 1
        if failed or refused:
            # Refused: most often AllSites.Read is not allowed for the app.
            _logger.warning(
                "connector.sharepoint.site_groups_unreadable", refused=refused, failed=failed
            )
        inside = {inner for group in found.values() for inner in group.groups}
        read, unanswered = await self._read_groups(
            sorted({*group_ids, *inside}), access_token=access_token
        )
        members = {group.group_id: group.members for group in read}
        accesses = await self._with_addresses(
            [
                ItemAccess.restricted(map(AccessPrincipal.user, sorted(g.people)))
                for g in found.values()
            ],
            access_token=access_token,
        )
        result = [group for group in read if group.group_id in group_ids]
        for (group_id, group), direct in zip(found.items(), accesses, strict=True):
            if group.groups & unanswered:
                continue  # the stored members stay until the next sync
            nested = [person for inner in group.groups for person in members.get(inner, ())]
            everyone = ItemAccess.restricted([*direct.readers, *nested]).readers
            result.append(GroupMembers(group_id=group_id, members=everyone))
        return result

    async def _site_group(self, at: _Round, drive_id: str, number: str) -> _SiteGroup:
        site = await self._site_of(at, drive_id)
        try:
            rows = await self._all_rows(
                access_token=site.token,
                url=f"https://{site.host}{site.path}/_api/web/sitegroups({number})/users",
                params={"$select": _USER_FIELDS},
                headers={"Accept": "application/json;odata=nometadata"},
                base=f"https://{site.host}",
            )
        except GraphNotFoundError:
            rows = []  # deleted
        group = _SiteGroup()
        for row in rows:
            _sort_in(row, group)
        return group

    async def _site_of(self, at: _Round, drive_id: str) -> _Site:
        known = at.sites.get(drive_id)
        if known is None:
            try:
                known = await self._find_site(at, drive_id)
            except (*READ_ERRORS, ConnectorAuthError) as exc:
                known = exc
            at.sites[drive_id] = known
        if isinstance(known, Exception):
            raise known
        return known

    async def _find_site(self, at: _Round, drive_id: str) -> _Site:
        drive = await self._request_json(
            access_token=at.graph_token,
            url=f"{GRAPH_BASE}/drives/{drive_id}",
            params={"$select": "id,sharepointIds"},
        )
        ids = drive.get("sharepointIds") or drive.get("sharePointIds")
        host, path = site_address(ids.get("siteUrl") if isinstance(ids, dict) else None)
        if at.tenant_hosts is None:
            root = await self._request_json(
                access_token=at.graph_token,
                url=f"{GRAPH_BASE}/sites/root",
                params={"$select": "siteCollection"},
            )
            at.tenant_hosts = tenant_hosts(root.get("siteCollection"))
        if host not in at.tenant_hosts:
            # The token of this tenant goes to its own SharePoint and nowhere else.
            raise ConnectorContentError("a library is on a host that is not the tenant's own")
        return _Site(host, path, await self._token_for(at, host))

    async def _token_for(self, at: _Round, host: str) -> str:
        known = at.tokens.get(host)
        if known is None:
            try:
                known = await _sharepoint_token(at.credential, host)
            except (ConnectorPermissionError, ConnectorProviderUnavailableError) as exc:
                known = exc
            at.tokens[host] = known
        if isinstance(known, Exception):
            raise known
        return known


async def _sharepoint_token(credential: dict[str, Any], host: str) -> str:
    """Microsoft does not end the refresh token it was asked with, so the new one in the answer
    is not kept."""
    refresh_token = str(credential.get("refresh_token") or "").strip()
    if not refresh_token:
        raise ConnectorPermissionError("the sign-in has no refresh token")
    try:
        answer = await HttpOAuthTokenClient(timeout_seconds=_SIGN_IN_TIMEOUT).refresh(
            provider_key=PROVIDER_KEY,
            refresh_token=refresh_token,
            scopes=[f"https://{host}/AllSites.Read"],
        )
    except OAuthUnavailableError:
        raise ConnectorProviderUnavailableError("the Microsoft sign-in did not answer") from None
    except OAuthLifecycleError:
        raise ConnectorPermissionError("AllSites.Read is not allowed for the app") from None
    return answer.access_token


def tenant_hosts(collection: Any) -> frozenset[str]:
    """The host Graph names for the root site, and the one of OneDrive that belongs to it."""
    named = str(collection.get("hostname") or "") if isinstance(collection, dict) else ""
    match = _HOST.fullmatch(named.lower())
    if match is None:
        raise ConnectorContentError("Microsoft Graph did not name the SharePoint host")
    return frozenset({match[0], f"{match[1]}-my.sharepoint.com"})


def site_address(address: Any) -> tuple[str, str]:
    """Host and path of a site. Anything that is not a plain https address is refused."""
    try:
        parts = urlsplit(str(address or ""))
        plain = parts.scheme == "https" and not (parts.query or parts.fragment)
        host = parts.netloc.lower()
    except ValueError:
        plain, host = False, ""
    if not plain or not _HOST.fullmatch(host):
        raise ConnectorContentError("Microsoft Graph gave no usable site address")
    names = [unquote(name) for name in parts.path.split("/") if name]
    if any(name in (".", "..") or "/" in name or "\\" in name for name in names):
        raise ConnectorContentError("Microsoft Graph gave no usable site address")
    return host, "".join(f"/{quote(name, safe='')}" for name in names)


def _sort_in(row: dict[str, Any], group: _SiteGroup) -> None:
    """A member that is not clearly one person or one whole group is left out."""
    kind = row.get("PrincipalType")
    if kind == _PERSON and not row.get("IsShareByEmailGuestUser"):
        found = row.get("AadObjectId")
        named = found if isinstance(found, dict) else {}
        person = str(named.get("NameId") or "").lower()
        if named.get("NameIdIssuer") == _ENTRA and ENTRA_ID.fullmatch(person):
            group.people.add(person)
    elif kind == _SECURITY_GROUP:
        whole = _WHOLE_GROUP.fullmatch(str(row.get("LoginName") or ""))
        if whole:
            group.groups.add(whole[1].lower())
