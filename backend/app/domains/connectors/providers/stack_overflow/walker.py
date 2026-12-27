"""One walk over everything a team holds, in slices the engine can stop between.

API v3 has no list of changes, so every run walks the lists of questions, articles and
collections. The cursor keeps what each listed item looked like (``known``); a delta reads
only what looks different, and asks for every missing item by id before it reports it gone.

A cursor is ``{"phase", "team", "page", "offset", "last", "known", "seen"}``; ``done`` starts a delta.
A full pass is the same walk with nothing known.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.stack_overflow.access import members_group_id
from app.domains.connectors.providers.stack_overflow.client import (
    StackClient,
    StackNotFoundError,
)
from app.domains.connectors.providers.stack_overflow.config import Settings
from app.domains.connectors.providers.stack_overflow.content import (
    PATHS,
    fingerprint,
    is_live,
    read_row,
    read_text,
)
from app.domains.connectors.providers.stack_overflow.normalizer import Row
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# Lists asked for in one call while nothing needs reading.
MAX_REQUESTS = 10
# Items read with their answers and comments in one call.
MAX_READS = 10
# One call has a time limit, and a question with many comments takes hundreds of requests.
MAX_REQUESTS_WITH_READS = 150
MAX_LIST_PAGES = 1000
MAX_ITEMS = 30_000
DONE = "done"
CONFIRM = "confirm"

Cursor = dict[str, Any]


@dataclass(frozen=True)
class Found:
    kind: str
    row: Row
    text: str | None
    text_hash: str


def kinds_of(settings: Settings) -> list[str]:
    chosen = ["question"]
    if settings.include_articles:
        chosen.append("article")
    if settings.include_collections:
        chosen.append("collection")
    return chosen


def start(settings: Settings, known: dict[str, str]) -> Cursor:
    return {
        "phase": kinds_of(settings)[0],
        "team": members_group_id(settings.account),
        "page": 1,
        "offset": 0,
        "known": known,
        "seen": {},
    }


def _following(settings: Settings, kind: str) -> str:
    kinds = kinds_of(settings)
    later = [name for name in PATHS if list(PATHS).index(name) > list(PATHS).index(kind)]
    return next((name for name in later if name in kinds), "")


async def _list(client: StackClient, kind: str, number: int) -> tuple[list[dict[str, Any]], bool]:
    try:
        page = await client.page(PATHS[kind], number, sort="creation", order="asc")
    except (StackNotFoundError, ConnectorPermissionError) as exc:
        if kind == "question":
            raise ConnectorPermissionError(
                "Stack Overflow shows no questions here. Check the team address and the token."
            ) from exc
        raise ConnectorPermissionError(
            f"Stack Overflow does not show the {kind}s of this team. "
            f"Turn off '{kind.capitalize()}s' in the settings if your plan has none."
        ) from exc
    if page.more and number >= MAX_LIST_PAGES:
        raise ConnectorProviderUnavailableError("A Stack Overflow list has too many pages.")
    return page.rows, page.more


async def _read(client: StackClient, kind: str, row: Row, mark: str | None) -> Found:
    try:
        text = await read_text(client, kind, row)
    except (ConnectorContentError, ConnectorPermissionError):
        # Listed but unreadable: kept as an item, and its download says why.
        return Found(kind, row, None, f"unread:{mark}")
    return Found(kind, row, text, hash_text(text))


async def walk(
    client: StackClient, settings: Settings, state: Cursor, page_size: int
) -> tuple[list[Found], Cursor]:
    """Lists until something was read, the share of this call is used, or all is listed."""
    state = {**state, "seen": dict(state["seen"])}
    known: dict[str, str] = state["known"]
    seen: dict[str, str] = state["seen"]
    budget = max(1, min(page_size, MAX_READS))
    found: list[Found] = []
    reads = 0

    def may_read() -> bool:
        return reads < budget and client.requests < MAX_REQUESTS_WITH_READS

    for _ in range(MAX_REQUESTS):
        kind = state["phase"]
        if kind not in kinds_of(settings) or found or not may_read():
            break
        number, offset = state["page"], state["offset"]
        rows, more = await _list(client, kind, number)
        ids = [row["id"] for row in rows]
        if number > 1 and offset == 0 and ids and ids == state.get("last"):
            raise ConnectorProviderUnavailableError("Stack Overflow repeats a page of a list.")
        position = offset
        while position < len(rows) and may_read():
            row = rows[position]
            position += 1
            key = f"{kind}:{row['id']}"
            if key in seen or not is_live(kind, row):
                continue
            mark = fingerprint(kind, row)
            if mark is not None and known.get(key) == mark:
                seen[key] = mark
                continue
            reads += 1
            item = await _read(client, kind, row, mark)
            # A list without a mark is compared by the text itself.
            value = mark if mark is not None else item.text_hash
            seen[key] = "" if item.text is None else value
            if mark is not None or known.get(key) != value:
                found.append(item)
        if len(seen) > MAX_ITEMS:
            raise ConnectorProviderUnavailableError("The team has more items than supported.")
        if position < len(rows):
            state["offset"] = position
        elif more:
            state.update(page=number + 1, offset=0, last=ids)
        else:
            state.update(phase=_following(settings, kind), page=1, offset=0, last=[])
    return found, state


async def still_there(client: StackClient, settings: Settings, key: str) -> bool:
    """Whether a known item still belongs to what is synced. Raises when unclear."""
    kind, _, number = key.partition(":")
    if kind not in kinds_of(settings) or not number.isdecimal():
        return False
    try:
        return await read_row(client, kind, int(number)) is not None
    except StackNotFoundError:
        return False
