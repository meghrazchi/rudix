"""ServiceNow sync adapter: ties the client, the walk, the access rules, and the text together."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

import httpx

from app.domains.connectors.providers.servicenow import normalizer
from app.domains.connectors.providers.servicenow.access import (
    Criterion,
    article_access,
    ticket_access,
    ticket_people,
)
from app.domains.connectors.providers.servicenow.client import ServiceNowClient
from app.domains.connectors.providers.servicenow.cursors import (
    DELTA,
    DONE,
    FULL,
    PassState,
    read_cursor,
)
from app.domains.connectors.providers.servicenow.directory import Directory, People
from app.domains.connectors.providers.servicenow.groups import resolve_groups
from app.domains.connectors.providers.servicenow.knowledge import (
    BASE_TABLE,
    Knowledge,
    load_knowledge,
    read_criteria,
)
from app.domains.connectors.providers.servicenow.query import (
    SYS_ID,
    Condition,
    Row,
    after,
    at_least,
    display_of,
    equals,
    format_time,
    ids_of,
    one_of,
    parse_time,
    value_of,
)
from app.domains.connectors.providers.servicenow.settings import (
    KNOWLEDGE,
    TABLES,
    ServiceNowSettings,
    parse_settings,
)
from app.domains.connectors.providers.servicenow.walker import (
    CREATED,
    UPDATED,
    HiddenRowsError,
    Walk,
    WalkPage,
    next_page,
    read_by_ids,
    require_utc,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

DELETED = "sys_audit_delete"
MAX_PAGE_SIZE = 100
# Covers clock differences and changes that were being saved when a pass started.
OVERLAP = timedelta(minutes=10)
DAYS_PER_MONTH = 30


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class _Target:
    """Where the items of this call belong."""

    organization_id: str
    connection_id: str
    external_source_id: str | None


@dataclass(frozen=True)
class _Seen:
    """A row of a page: its item, or None when it must not be in Rudix."""

    provider_item_id: str
    item: NormalizedExternalItem | None


def _narrow(settings: ServiceNowSettings, source_id: str | None) -> ServiceNowSettings:
    """Only the chosen source: ``kb:<sys_id>`` or ``table:<name>``."""
    if source_id is None:
        return settings
    kind, _, name = source_id.partition(":")
    if kind == "kb" and SYS_ID.fullmatch(name):
        return replace(settings, tables=(KNOWLEDGE,), knowledge_base_ids=(name,))
    if kind == "table" and name in TABLES:
        return replace(settings, tables=(name,))
    raise ConnectorContentError("This is not a ServiceNow source")


class ServiceNowConnectorAdapter(ConnectorProviderAdapter):
    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = _now,
    ) -> None:
        self._transport = transport
        self._now = now

    def _client(self, credential: dict, source_id: str | None = None) -> ServiceNowClient:
        return ServiceNowClient(_narrow(parse_settings(credential), source_id), self._transport)

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        target = _Target(organization_id, connection_id, external_source_id)
        async with self._client(decrypted_credential, provider_source_id) as client:
            state = read_cursor(cursor)
            if state is None:
                # An empty first page: a full pass then always leaves a cursor for the delta.
                state = await self._new_state(client, FULL)
                return ItemPage([], state.to_cursor(), True)
            if state.mode != FULL:
                raise ConnectorContentError("The ServiceNow cursor belongs to a delta")
            table = _step(client.settings.tables, state)
            page = await next_page(
                client, _walk(client.settings, table, state), state.position, _limit(page_size)
            )
            seen = await self._records(client, table, page, target)
            following = _advance(state, page, len(client.settings.tables))
            return ItemPage(
                [entry.item for entry in seen if entry.item is not None],
                following.to_cursor() if following else None,
                following is not None,
            )

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        target = _Target(organization_id, connection_id, external_source_id)
        async with self._client(decrypted_credential, provider_source_id) as client:
            state = read_cursor(cursor)
            if state is None or state.mode != DELTA:
                state = await self._new_delta(client, state)
            steps = (DELETED, *client.settings.tables)
            table = _step(steps, state)
            if table == DELETED:
                items, page = await _deletions(client, state, _limit(page_size))
            else:
                if state.position is None and state.since:
                    await require_utc(client, table, UPDATED)
                page = await next_page(
                    client, _walk(client.settings, table, state), state.position, _limit(page_size)
                )
                seen = await self._records(client, table, page, target)
                items = [
                    DeltaItem(
                        entry.provider_item_id, is_deleted=entry.item is None, item=entry.item
                    )
                    for entry in seen
                ]
            following = _advance(state, page, len(steps))
            if following is None:
                done = PassState(mode=DONE, started_at=state.started_at, scope=state.scope)
                return DeltaPage(items, done.to_cursor(), False)
            return DeltaPage(items, following.to_cursor(), True)

    async def _new_state(self, client: ServiceNowClient, mode: str) -> PassState:
        now = self._now()
        settings = client.settings
        knowledge = Knowledge()
        if KNOWLEDGE in settings.tables:
            knowledge = await load_knowledge(
                client, settings.knowledge_base_ids, closed_when_refused=True
            )
        history = now - timedelta(days=DAYS_PER_MONTH * settings.history_months)
        return PassState(
            mode=mode,
            started_at=format_time(now),
            scope=hash_dict([settings.fingerprint(), knowledge.fingerprint()]),
            history_from=format_time(history),
        )

    async def _new_delta(self, client: ServiceNowClient, last: PassState | None) -> PassState:
        """Changes since the last pass started; everything when settings or bases changed."""
        state = await self._new_state(client, DELTA)
        if last is None or last.scope != state.scope:
            return state
        return replace(state, since=format_time(parse_time(last.started_at) - OVERLAP))

    async def _records(
        self, client: ServiceNowClient, table: str, page: WalkPage, target: _Target
    ) -> list[_Seen]:
        """The rows of a page as items with access, last version of a repeated row only."""
        rows = {value_of(row, "sys_id") or "": row for row in page.rows}
        if not rows:
            return []
        settings = client.settings
        seen: list[_Seen] = []
        knowledge = Knowledge()
        people: People = {}
        if table == KNOWLEDGE:
            knowledge = await load_knowledge(
                client, settings.knowledge_base_ids, closed_when_refused=True
            )
            knowledge.criteria.update(await _article_criteria(client, rows.values()))
        else:
            wanted = {key for row in rows.values() for key in ticket_people(table, row)}
            try:
                people = await Directory(client).active_users(wanted)
            except ConnectorPermissionError:
                pass  # Without people an incident is open to confirmed roles only.
        for sys_id, row in rows.items():
            name = normalizer.item_id(table, sys_id)
            if table == KNOWLEDGE:
                if not self._is_wanted_article(settings, knowledge, row):
                    seen.append(_Seen(name, None))
                    continue
                base = knowledge.bases.get(value_of(row, "kb_knowledge_base") or "")
                access = article_access(row, base, knowledge.criteria)
            else:
                access = ticket_access(table, row, settings, people)
            item = normalizer.normalize(
                table,
                row,
                settings=settings,
                access=access,
                organization_id=target.organization_id,
                connection_id=target.connection_id,
                external_source_id=target.external_source_id,
                oversized=sys_id in page.oversized,
            )
            seen.append(_Seen(name, item))
        return seen

    def _is_wanted_article(
        self, settings: ServiceNowSettings, knowledge: Knowledge, row: Row
    ) -> bool:
        """Published, in a chosen base, and that base is not known to be inactive."""
        base_id = value_of(row, "kb_knowledge_base") or ""
        base = knowledge.bases.get(base_id)
        chosen = not settings.knowledge_base_ids or base_id in settings.knowledge_base_ids
        return (
            chosen
            and (base is None or base.active)
            and normalizer.is_published(row, self._now().date())
        )

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        """The text of one record; None when it is gone or no longer published."""
        table, sys_id = normalizer.parse_item_id(provider_item_id)
        async with self._client(decrypted_credential) as client:
            page = await client.get_rows(
                table,
                [equals("sys_id", sys_id)],
                fields=_fields(client.settings, table),
                order=("sys_id",),
                limit=1,
                display=True,
            )
            if not page.rows:
                return None
            row = page.rows[0]
            if table == KNOWLEDGE and not normalizer.is_published(row, self._now().date()):
                return None
            text = normalizer.record_text(table, row, client.settings)
        return text.encode("utf-8"), f"{table}-{sys_id}.txt", "text/plain"

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        async with self._client(decrypted_credential) as client:
            return await resolve_groups(client, group_ids, self._now().date())

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Knowledge bases by sys_id. ``query`` is matched here and never sent as a query."""
        conditions = [after("sys_id", cursor)] if cursor else []
        async with self._client(decrypted_credential) as client:
            page = await client.get_rows(
                BASE_TABLE,
                conditions,
                fields=("title", "active"),
                order=("sys_id",),
                limit=_limit(page_size),
            )
            if not page.rows and not page.is_last:
                raise HiddenRowsError("The connected account cannot see the knowledge bases")
            url = client.settings.base_url
        needle = (query or "").strip().casefold()
        sources = []
        for row in page.rows:
            sys_id, title = value_of(row, "sys_id") or "", display_of(row, "title").strip()
            if value_of(row, "active") != "false" and needle in title.casefold():
                link = f"{url}/{BASE_TABLE}.do?sys_id={sys_id}"
                sources.append(
                    ExternalSource(f"kb:{sys_id}", title or sys_id, "knowledge_base", link)
                )
        return SourcePage(sources, None if page.is_last else value_of(page.rows[-1], "sys_id"))


def _limit(page_size: int) -> int:
    return max(1, min(page_size, MAX_PAGE_SIZE))


def _fields(settings: ServiceNowSettings, table: str) -> tuple[str, ...]:
    if table == KNOWLEDGE:
        return normalizer.ARTICLE_FIELDS
    return normalizer.ticket_fields(settings)


def _step(steps: Sequence[str], state: PassState) -> str:
    """The table of this step; the settings may have changed while a pass was waiting."""
    if not 0 <= state.step < len(steps):
        raise ConnectorContentError("ServiceNow settings changed during the sync; start it again")
    return steps[state.step]


def _advance(state: PassState, page: WalkPage, steps: int) -> PassState | None:
    """The state for the next request; None after the last table."""
    if page.next_position is not None:
        return replace(state, position=page.next_position)
    if state.step + 1 < steps:
        return replace(state, step=state.step + 1, position=None)
    return None


def _walk(settings: ServiceNowSettings, table: str, state: PassState) -> Walk:
    """A delta asks for all changed articles, so retired and moved ones are noticed."""
    conditions: list[Condition] = []
    since = state.since
    if table != KNOWLEDGE:
        since = max(since, state.history_from)
    elif state.mode == FULL:
        conditions.append(equals("workflow_state", "published"))
        if settings.knowledge_base_ids:
            conditions.append(one_of("kb_knowledge_base", settings.knowledge_base_ids))
    if since:
        conditions.append(at_least(UPDATED, since))
    return Walk(
        table,
        tuple(conditions),
        _fields(settings, table),
        body_fields=normalizer.BODY_FIELDS,
        display=True,
    )


async def _article_criteria(
    client: ServiceNowClient, rows: Iterable[Row]
) -> dict[str, Criterion | None]:
    """The criteria named on the articles themselves; none when they may not be read."""
    lists = ("can_read_user_criteria", "cannot_read_user_criteria")
    wanted = {key for row in rows for name in lists for key in ids_of(value_of(row, name) or "")}
    try:
        return await read_criteria(client, wanted)
    except ConnectorPermissionError:
        return {}


async def _deletions(
    client: ServiceNowClient, state: PassState, limit: int
) -> tuple[list[DeltaItem], WalkPage]:
    """Deleted records, when the account may read them; the next full pass finds the others."""
    nothing: tuple[list[DeltaItem], WalkPage] = ([], WalkPage([], None))
    if not state.since:
        return nothing
    walk = Walk(
        DELETED,
        (one_of("tablename", client.settings.tables), at_least(CREATED, state.since)),
        ("tablename", "documentkey"),
        time_field=CREATED,
    )
    try:
        if state.position is None:
            await require_utc(client, DELETED, CREATED)
        page = await next_page(client, walk, state.position, limit)
    except (ConnectorPermissionError, ConnectorContentError):
        # Only this list is optional. The same doubts about a synced table stop the pass.
        return nothing
    gone: dict[str, set[str]] = {}
    for row in page.rows:
        key = value_of(row, "documentkey") or ""
        if SYS_ID.fullmatch(key):
            gone.setdefault(value_of(row, "tablename") or "", set()).add(key)
    items: list[DeltaItem] = []
    for table, keys in sorted(gone.items()):
        # A deleted record can be restored without a new update time.
        back = await read_by_ids(client, table, "sys_id", sorted(keys), ())
        keys -= {value_of(row, "sys_id") or "" for row in back.rows}
        items += [
            DeltaItem(normalizer.item_id(table, key), is_deleted=True) for key in sorted(keys)
        ]
    return items, page
