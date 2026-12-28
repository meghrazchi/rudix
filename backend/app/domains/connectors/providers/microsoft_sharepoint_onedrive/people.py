"""Verified addresses of people, members of groups, and the account behind a sign-in."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.http import (
    GRAPH_BASE,
    GraphHttp,
    GraphNotFoundError,
)
from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    AccessPrincipalKind,
    GroupMembers,
    ItemAccess,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_logger = get_logger("connectors.microsoft_sharepoint_onedrive")
ENTRA_ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_USER_FIELDS = "id,mail,userPrincipalName"
_USERS_PER_REQUEST = 15
_MEMBERS_PER_PAGE = 999
REFUSED = (ConnectorPermissionError, ConnectorContentError)
READ_ERRORS = (*REFUSED, ConnectorProviderUnavailableError, ConnectorRateLimitError)


def verified_email(user: dict[str, Any], domains: frozenset[str]) -> str | None:
    """The address, only when the customer's own tenant vouches for it.

    A guest's address was typed by whoever sent the invitation. A guest is recognized by the
    sign-in name; without one nothing is known, and there is no address.
    """
    sign_in_name = str(user.get("userPrincipalName") or "").strip().lower()
    if not sign_in_name or "#ext#" in sign_in_name:
        return None
    email = str(user.get("mail") or "").strip().lower()
    name, _, domain = email.rpartition("@")
    return email if name and domain in domains and len(email) <= 320 else None


class GraphPeople(GraphHttp):
    async def _organization(self, access_token: str) -> dict[str, Any]:
        """The tenant's id and proven domains. A personal account has none."""
        rows = await self._all_rows(
            access_token=access_token,
            url=f"{GRAPH_BASE}/organization",
            params={"$select": "id,verifiedDomains"},
        )
        return rows[0] if len(rows) == 1 else {}

    async def _domains(self, access_token: str) -> frozenset[str]:
        found = (await self._organization(access_token)).get("verifiedDomains")
        names = [domain.get("name") for domain in found or [] if isinstance(domain, dict)]
        return frozenset(str(name).strip().lower() for name in names if name)

    async def _with_addresses(
        self, accesses: Sequence[ItemAccess], *, access_token: str
    ) -> list[ItemAccess]:
        """The same readers, people with their verified address where it can be read.

        Without an address a person can still link their account. An account that Microsoft no
        longer knows, or that has no verified address any more, loses the stored one: somebody
        else can have that address today.
        """
        wanted = sorted(
            {
                reader.provider_id
                for access in accesses
                for reader in access.readers
                if reader.kind is AccessPrincipalKind.user
                and ENTRA_ID.fullmatch(reader.provider_id)
            }
        )
        emails: dict[str, str | None] = {}
        try:
            domains = await self._domains(access_token) if wanted else frozenset()
            for start in range(0, len(wanted) if domains else 0, _USERS_PER_REQUEST):
                part = wanted[start : start + _USERS_PER_REQUEST]
                ids = ",".join(f"'{user}'" for user in part)
                rows = await self._all_rows(
                    access_token=access_token,
                    url=f"{GRAPH_BASE}/users",
                    params={"$filter": f"id in ({ids})", "$select": _USER_FIELDS},
                )
                emails.update(dict.fromkeys(user.lower() for user in part))
                for row in rows:
                    emails[str(row.get("id") or "").lower()] = verified_email(row, domains)
        except REFUSED:
            _logger.info("connector.sharepoint.addresses_unreadable")
        return [_addressed(access, emails) for access in accesses]

    async def _read_groups(
        self, group_ids: Sequence[str], *, access_token: str
    ) -> tuple[list[GroupMembers], set[str]]:
        """Members of Microsoft 365 and security groups, those of nested groups included.

        A group that cannot be read is left out, never guessed. A deleted one has no members.
        The second value names those without an answer this time.
        """
        groups = [group_id for group_id in group_ids if ENTRA_ID.fullmatch(group_id)]
        if not groups:
            return [], set()
        try:
            domains = await self._domains(access_token)
        except REFUSED:
            domains = frozenset()
        found: list[GroupMembers] = []
        failed: set[str] = set()
        refused = 0
        for group_id in groups:
            try:
                rows = await self._all_rows(
                    access_token=access_token,
                    url=f"{GRAPH_BASE}/groups/{group_id}/transitiveMembers/microsoft.graph.user",
                    params={"$count": "true", "$select": _USER_FIELDS, "$top": _MEMBERS_PER_PAGE},
                    headers={"ConsistencyLevel": "eventual"},
                )
            except GraphNotFoundError:
                rows = []
            except ConnectorPermissionError:
                refused += 1
                continue
            except READ_ERRORS:
                failed.add(group_id)
                continue
            found.append(GroupMembers(group_id=group_id, members=_people(rows, domains)))
        if failed or refused:
            # Refused: most often no administrator has allowed GroupMember.ReadBasic.All.
            _logger.warning(
                "connector.sharepoint.members_unreadable", refused=refused, failed=len(failed)
            )
        return found, failed


def _addressed(access: ItemAccess, emails: dict[str, str | None]) -> ItemAccess:
    """``emails``: only people Microsoft was asked about, None for those without an address."""
    if not access.readers:
        return access
    return ItemAccess.restricted(
        AccessPrincipal.user(
            reader.provider_id,
            emails.get(reader.provider_id.lower()),
            email_ended=reader.provider_id.lower() in emails,
        )
        if reader.kind is AccessPrincipalKind.user
        else reader
        for reader in access.readers
    )


def _people(rows: Iterable[dict[str, Any]], domains: frozenset[str]) -> tuple[AccessPrincipal, ...]:
    people = {
        user_id: AccessPrincipal.user(
            user_id, verified_email(row, domains), email_ended=bool(domains)
        )
        for row in rows
        if (user_id := str(row.get("id") or "").strip())
    }
    return tuple(people[user_id] for user_id in sorted(people))
