"""What holds for a whole Zoho organization: people, rights, and which fields to read.

Reading it costs about 20 API credits, so an adapter remembers it for a few minutes.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from app.domains.connectors.providers.zoho_crm.access import FIELD_BITS, People, User
from app.domains.connectors.providers.zoho_crm.client import (
    ZohoClient,
    ZohoNotFoundError,
    ZohoRequestError,
)
from app.domains.connectors.providers.zoho_crm.config import ZohoConfig
from app.domains.connectors.providers.zoho_crm.normalizer import MODULES, STATUS, record_id
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

USERS_PER_PAGE = 200
MAX_USER_PAGES = 100
_READABLE = frozenset({"read_only", "read_write"})
# Linked records and notes are not read as items, but their rights decide what a text may hold.
_ASKED = (*MODULES, "Contacts", "Notes")


@dataclass(frozen=True)
class Facts:
    org: str
    currency: str
    people: People
    # Module that can be read -> fields everybody who may view the module sees. Empty when Zoho
    # refuses all of the chosen modules.
    columns: Mapping[str, frozenset[str]]
    # Modules that have a record status.
    with_status: frozenset[str]
    # Modules whose texts hold the notes.
    noted: frozenset[str]
    # Changes when texts or the readers named on items change for records nobody touched.
    fingerprint: str

    def names(self, module: str) -> frozenset[str]:
        """What a text of the module can hold: its fields, and ``Notes``."""
        return self.columns[module] | ({"Notes"} if module in self.noted else set())


def rows_of(payload: Mapping[str, Any] | None, name: str) -> list[dict[str, Any]]:
    """The rows of an answer; an answer without the list is not taken for an empty one."""
    if payload is None:
        return []
    rows = payload.get(name)
    if not isinstance(rows, list):
        raise ConnectorProviderUnavailableError("Zoho CRM returned an invalid list")
    return [row for row in rows if isinstance(row, dict)]


def has_more(payload: Mapping[str, Any] | None) -> bool:
    info = (payload or {}).get("info")
    return isinstance(info, dict) and info.get("more_records") is True


def _id(value: Any) -> str | None:
    return record_id(value.get("id")) if isinstance(value, Mapping) else None


async def load_facts(client: ZohoClient, config: ZohoConfig) -> Facts:
    me = [_id(row) for row in rows_of(await client.get("/users", {"type": "CurrentUser"}), "users")]
    admins = {_id(row) for row in await _users(client, "ActiveConfirmedAdmins")} - {None}
    if len(me) != 1 or me[0] not in admins:
        raise ConnectorPermissionError("Connect Zoho CRM again as a Zoho CRM administrator")
    users = {
        key: User(
            email=str(row.get("email") or "").strip() or None,
            profile=_id(row.get("profile")),
            role=_id(row.get("role")),
            admin=key in admins,
        )
        for row in await _users(client, "ActiveConfirmedUsers")
        if (key := _id(row)) and row.get("status") == "active" and row.get("confirm") is True
    }
    org = next(iter(rows_of(await client.get("/org"), "org")), {})
    number = record_id(org.get("zgid"))
    if number is None:
        raise ConnectorProviderUnavailableError("Zoho CRM did not name the organization")
    hierarchy = org.get("hierarchy_preferences")
    kind = hierarchy.get("type") if isinstance(hierarchy, dict) else None
    roles = rows_of(await client.get("/settings/roles"), "roles")
    shared = rows_of(await client.get("/settings/data_sharing"), "data_sharing")
    people = People(
        users=users,
        roles={key: _id(row.get("reporting_to")) for row in roles if (key := _id(row))},
        by_role=str(kind).lower() == "role_hierarchy",
        viewers=await _viewers(client, {user.profile for user in users.values()}),
        sharing={
            str(row["module"].get("api_name")): str(row.get("share_type"))
            for row in shared
            if isinstance(row.get("module"), dict)
        },
    )
    return await _with_fields(client, config, people, number, str(org.get("iso_code") or ""))


async def _users(client: ZohoClient, kind: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for page in range(1, MAX_USER_PAGES + 1):
        answer = await client.get(
            "/users", {"type": kind, "page": page, "per_page": USERS_PER_PAGE}
        )
        found += rows_of(answer, "users")
        if not has_more(answer):
            return found
    raise ConnectorProviderUnavailableError("The Zoho CRM user list does not end")


async def _viewers(client: ZohoClient, profiles: set[str | None]) -> dict[str, frozenset[str]]:
    """Which of the profiles in use may view a module. Only an explicit permission counts."""
    found: dict[str, set[str]] = {module: set() for module in _ASKED}
    for profile in sorted(key for key in profiles if key):
        try:
            answer = await client.get(f"/settings/profiles/{profile}")
        except ZohoRequestError:
            continue  # deleted meanwhile
        for row in rows_of(answer, "profiles"):
            # Accounts of a customer portal and of the reduced kind are no full users.
            if _id(row) != profile or row.get("type") in ("lite_profile", "portal_profile"):
                continue
            for module in _ASKED:
                if _views(row.get("permissions_details"), module):
                    found[module].add(profile)
    return {module: frozenset(keys) for module, keys in found.items()}


def _views(details: Any, module: str) -> bool:
    entries = [
        entry
        for entry in (details if isinstance(details, list) else [])
        if isinstance(entry, dict)
        and entry.get("module") == module
        and str(entry.get("name")).startswith("Crm_Implied_View_")
    ]
    # Zoho: whoever may open a record sees its notes. A profile can only take that away.
    return (bool(entries) or module == "Notes") and all(
        entry.get("enabled") is True for entry in entries
    )


async def _with_fields(
    client: ZohoClient, config: ZohoConfig, people: People, org: str, currency: str
) -> Facts:
    columns: dict[str, frozenset[str]] = {}
    sees: dict[str, dict[str, frozenset[str]]] = {}
    with_status = set()
    for module in config.modules:
        try:
            answer = await client.get("/settings/fields", {"module": module})
            if not await is_readable(client, module):
                continue
        except (ZohoRequestError, ConnectorPermissionError):
            continue  # the organization or edition does not have this module
        fields = rows_of(answer, "fields")
        if any(row.get("api_name") == STATUS for row in fields):
            with_status.add(module)
        sees[module] = _seen_fields(module, fields, people)
        # One text is kept for all readers: only what no profile with the module is kept from.
        columns[module] = _shape_names(module).intersection(*sees[module].values())
    noted: frozenset[str] = frozenset()
    if config.include_notes and await _notes_answer(client):
        viewers = people.viewers
        noted = frozenset(name for name in columns if viewers[name] <= viewers["Notes"])
    material = [
        org,
        currency,
        sorted((name, sorted(found)) for name, found in columns.items()),
        sorted(noted),
        # A default that changes moves records between the group of all and the owner's group.
        sorted((name, people.is_public(name), name in people.sharing) for name in columns),
    ]
    digest = hashlib.sha256(json.dumps(material).encode("utf-8")).hexdigest()
    return Facts(
        org=org,
        currency=currency,
        people=replace(people, org=org, sees=sees),
        columns=columns,
        with_status=frozenset(with_status),
        noted=noted,
        fingerprint=digest[:32],
    )


def _shape_names(module: str) -> frozenset[str]:
    return frozenset(FIELD_BITS[module]) - {"Notes"}


def _seen_fields(
    module: str, fields: list[dict[str, Any]], people: People
) -> dict[str, frozenset[str]]:
    """Profile that may view the module -> the fields it sees. The name of a linked record only
    when the profile may also read that record, whoever owns it."""
    viewers = people.viewers[module]
    targets = {column.api_name: column.target for column in MODULES[module].columns}
    found: dict[str, set[str]] = {profile: set() for profile in viewers}
    for profile in viewers & people.viewers["Notes"]:
        found[profile].add("Notes")
    for row in fields:
        name, profiles = row.get("api_name"), row.get("profiles")
        if name not in _shape_names(module) or not isinstance(profiles, list):
            continue
        allowed = {
            _id(entry)
            for entry in profiles
            if isinstance(entry, dict) and entry.get("permission_type") in _READABLE
        }
        if target := targets.get(name):
            allowed &= people.viewers[target] if people.is_public(target) else set()
        for profile in viewers & allowed:
            found[profile].add(name)
    return {profile: frozenset(names) for profile, names in found.items()}


async def is_readable(client: ZohoClient, module: str) -> bool:
    """Whether Zoho gives the records of the module to this sign-in. An unclear answer says yes:
    only a refusal takes the readers of the records away."""
    try:
        await client.get(f"/{module}", {"fields": "Modified_Time", "per_page": 1})
    except (ZohoNotFoundError, ConnectorPermissionError):
        return False
    except ConnectorContentError:
        pass
    return True


async def _notes_answer(client: ZohoClient) -> bool:
    try:
        await client.get("/Notes", {"fields": "Parent_Id", "per_page": 1})
    except (ZohoRequestError, ConnectorPermissionError):
        return False
    return True
