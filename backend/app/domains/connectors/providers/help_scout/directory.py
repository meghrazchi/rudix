"""Users and inboxes of the account, from the Inbox API."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.connectors.providers.help_scout.access import (
    inbox_of,
    people,
    users_group,
)
from app.domains.connectors.providers.help_scout.client import (
    CLOSED,
    MAX_LIST_PAGES,
    HelpScoutClient,
)
from app.domains.connectors.providers.help_scout.conversations import conversation_page
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

_REFUSED = "Help Scout refused access. Check the user who created the app."


async def every(
    client: HelpScoutClient, path: str, name: str, params: Mapping[str, str | int] | None = None
) -> list[dict[str, Any]]:
    """All pages of an Inbox API list; never ends early without an error."""
    found: list[dict[str, Any]] = []
    for number in range(1, MAX_LIST_PAGES + 1):
        data = await client.inbox(path, {**(params or {}), "page": number})
        page = data.get("page")
        total = page.get("totalPages") if isinstance(page, Mapping) else None
        embedded = data.get("_embedded", {})
        rows = embedded.get(name, []) if isinstance(embedded, Mapping) else None
        if (
            type(total) is not int
            or not isinstance(rows, list)
            or not all(isinstance(row, dict) for row in rows)
        ):
            raise ConnectorProviderUnavailableError("The Help Scout answer is not a list.")
        found.extend(rows)
        if number >= total:
            return found
    raise ConnectorProviderUnavailableError("The Help Scout list has too many pages.")


async def company(client: HelpScoutClient, *, fresh: bool = False) -> str:
    """The account the app belongs to. An app never changes its account, so it is remembered;
    ``fresh`` asks again, which also tries the keys."""
    if not fresh and (stored := client.remembered("company")):
        return stored
    try:
        number = (await client.inbox("/v2/users/me")).get("companyId")
    except ConnectorContentError as exc:
        raise ConnectorPermissionError(_REFUSED) from exc
    if type(number) is not int:
        raise ConnectorProviderUnavailableError("Help Scout did not say which account this is.")
    client.remember("company", str(number))
    return str(number)


async def inboxes(client: HelpScoutClient) -> list[dict[str, Any]]:
    try:
        rows = await every(client, "/v2/mailboxes", "mailboxes")
    except ConnectorContentError as exc:
        raise ConnectorPermissionError(_REFUSED) from exc
    return [row for row in rows if type(row.get("id")) is int]


async def account_ids(
    client: HelpScoutClient, memory: ScopedMemory[frozenset[str]]
) -> frozenset[str]:
    """``u<id>`` for every user and ``m<id>`` for every inbox of the app's account."""
    scoped = bool(client.credential.get("connection_scope"))
    credential = dict(client.credential)
    if scoped and (stored := memory.get(credential, client.keys.fingerprint)) is not None:
        return stored
    try:
        users = await every(client, "/v2/users", "users")
    except ConnectorContentError as exc:
        raise ConnectorPermissionError(_REFUSED) from exc
    found = {f"u{row['id']}" for row in users if type(row.get("id")) is int}
    found |= {f"m{row['id']}" for row in await inboxes(client)}
    ids = frozenset(found)
    if scoped:
        memory.put(credential, client.keys.fingerprint, ids)
    return ids


async def group_members(
    client: HelpScoutClient, group_ids: Sequence[str], since: str
) -> list[GroupMembers]:
    """An inbox that is gone, or whose conversations may not be read, gives nobody anything,
    and neither does a group of another account."""
    account = await company(client)
    result: list[GroupMembers] = []
    for group_id in group_ids:
        params: dict[str, str | int] = {}
        try:
            if group_id != users_group(account):
                number = inbox_of(group_id, account)
                if number is None:
                    result.append(GroupMembers(group_id=group_id))
                    continue
                try:
                    await client.inbox(f"/v2/mailboxes/{number}")
                    await conversation_page(client, number, since, None)
                except CLOSED:
                    result.append(GroupMembers(group_id=group_id))
                    continue
                params = {"mailbox": number}
            rows = await every(client, "/v2/users", "users", params)
        except (ConnectorContentError, ConnectorPermissionError):
            continue  # cannot be read: the stored members stay, for a while
        result.append(GroupMembers(group_id=group_id, members=people(rows)))
    return result
