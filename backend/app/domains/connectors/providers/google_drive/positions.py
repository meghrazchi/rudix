"""Where the change logs stand: one of the account, and one of every shared drive that is read.

Google keeps a log per shared drive. The log of the account does not tell reliably what happens
to the files in them, permissions included, so each one is followed on its own. The cursor holds
``changes`` (the account) and ``drives``: id -> [position, restrictions of the drive].
``account`` says whose log it is: after a sign-in with another account the positions do not count.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.providers.google_drive.readers import rule_of
from app.domains.connectors.providers.google_drive.sources import MY_DRIVE
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

_DRIVES_PER_PAGE = 50
# Present while the shared drives are looked up, before anything is listed.
LOOKING_UP = "drives_page"


def rules(state: dict[str, Any]) -> dict[str, str]:
    return {drive_id: rule for drive_id, (_, rule) in (state.get("drives") or {}).items()}


def kept(state: dict[str, Any]) -> dict[str, Any]:
    """What the next delta needs."""
    names = ("changes", "drives", "scope", "account")
    return {name: state[name] for name in names if name in state}


async def is_of_other_account(client: DriveClient, state: dict[str, Any]) -> bool:
    known = state.get("account")
    return bool(known) and known != await client.own_account()


async def begin(
    client: DriveClient, state: dict[str, Any], roots: list[str] | None, all_drives: bool
) -> None:
    """Take every position before the listing, so that nothing in between gets lost."""
    if account := await client.own_account():
        state["account"] = account
    state["changes"] = await client.start_of_changes()
    state["drives"] = {}
    if roots:
        state.setdefault("folder_queue", await _open_roots(client, state, roots))
    elif all_drives and "folder_queue" not in state:
        state[LOOKING_UP] = ""


async def look_up_drives(client: DriveClient, state: dict[str, Any]) -> None:
    """One page of the shared drives of the account."""
    drives, following = await client.list_drives(
        page_token=state.pop(LOOKING_UP) or None, size=_DRIVES_PER_PAGE
    )
    state["drives"] = dict(state["drives"])
    for drive in drives:
        await _follow(client, state, str(drive["id"]))
    if following:
        state[LOOKING_UP] = following


async def _open_roots(client: DriveClient, state: dict[str, Any], roots: list[str]) -> list[str]:
    """The chosen folders that still can be opened."""
    found = []
    for root in roots:
        place = await client.place_of(root)
        if place is None:
            continue
        found.append(root)
        drive_id = place.get("driveId")
        if not drive_id and not place.get("parents") and root != MY_DRIVE:
            # The id of a shared drive is also that of its top folder.
            drive_id = root
        if drive_id and drive_id not in state["drives"]:
            await _follow(client, state, str(drive_id))
    if not found:
        raise ConnectorPermissionError(
            "None of the chosen Google Drive folders can be opened with this account."
        )
    return found


async def _follow(client: DriveClient, state: dict[str, Any], drive_id: str) -> None:
    try:
        position = await client.start_of_changes(drive_id)
    except (ConnectorPermissionError, ConnectorContentError):
        # Not a member: Google then tells changes in the log of the account.
        return
    # Read after the position, so that restrictions that change in between are in the log.
    drive = await client.drive(drive_id)
    if drive is not None:
        state["drives"][drive_id] = [position, rule_of(drive)]
