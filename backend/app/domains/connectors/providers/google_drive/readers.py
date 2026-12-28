"""Asks who may read a file, once per folder within one adapter call.

Nothing is remembered between calls: a permission that changed must show at once.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.google_drive.access import (
    address,
    domain_of,
    item_access,
)
from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.providers.google_drive.normalizer import (
    _first_parent,
    is_google_folder,
)
from app.domains.connectors.schemas.access import ItemAccess

_MEMBERS, _DOMAIN = "members", "domain"


def rule_of(drive: Mapping[str, Any]) -> str:
    """The restrictions of a shared drive as a short text. What is missing counts as restricted."""
    given = drive.get("restrictions")
    given = given if isinstance(given, dict) else {}
    named = {_MEMBERS: given.get("driveMembersOnly"), _DOMAIN: given.get("domainUsersOnly")}
    return ",".join(name for name, value in named.items() if value is not False)


class Readers:
    def __init__(self, client: DriveClient, rules: Mapping[str, str] | None = None) -> None:
        self._client = client
        self._rules: dict[str, str | None] = dict(rules or {})
        self._rows: dict[str, list[dict[str, Any]] | None] = {}
        self._own_domain: str | None = None

    async def of(self, file: Mapping[str, Any]) -> ItemAccess:
        drive_id = file.get("driveId")
        if not drive_id:
            # Google leaves the list out when the connected account may not share the file.
            return item_access(file.get("permissions"))
        rule = await self._rule(str(drive_id))
        if rule is None:
            return ItemAccess.unknown()
        domain = await self._domain() if _DOMAIN in rule else None
        if domain == "":
            return ItemAccess.unknown()
        rows = await self._permissions(self._where(dict(file)))
        return item_access(rows, members_only=_MEMBERS in rule, domain=domain)

    @staticmethod
    def _where(file: dict[str, Any]) -> str:
        """A file without permissions of its own has those of its folder."""
        parent = _first_parent(file)
        inherits = file.get("hasAugmentedPermissions") is False
        if parent and inherits and not is_google_folder(file.get("mimeType")):
            return parent
        return str(file["id"])

    async def _rule(self, drive_id: str) -> str | None:
        if drive_id not in self._rules:
            drive = await self._client.drive(drive_id)
            self._rules[drive_id] = None if drive is None else rule_of(drive)
        return self._rules[drive_id]

    async def _permissions(self, file_id: str) -> list[dict[str, Any]] | None:
        if file_id not in self._rows:
            self._rows[file_id] = await self._client.permissions(file_id)
        return self._rows[file_id]

    async def _domain(self) -> str:
        """The domain of the connected account: it can open the drive, so this is its domain."""
        if self._own_domain is None:
            email = address(await self._client.own_address())
            self._own_domain = domain_of(email) if email else ""
        return self._own_domain
