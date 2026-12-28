"""Salesforce connector adapter (REST API, read-only).

Full pass: one task per object, pages in id order. Delta: changed records by SystemModstamp,
then articles that are no longer published, and deleted records.
See ``docs/connectors/salesforce.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.salesforce.access import (
    SHARING_PRIVATE,
    AccessSnapshot,
    Directory,
    GroupReference,
    group_people,
    own_account,
    parse_time,
)
from app.domains.connectors.providers.salesforce.client import SalesforceClient
from app.domains.connectors.providers.salesforce.config import SalesforceConfig
from app.domains.connectors.providers.salesforce.normalizer import RenderedRecord, render_record
from app.domains.connectors.providers.salesforce.org import (
    extend_directory,
    load_emails,
    load_plans,
    load_shares,
    resolve_objects,
)
from app.domains.connectors.providers.salesforce.plan import (
    ARTICLE_SUFFIX,
    ObjectPlan,
    checked_id,
    id_query,
    online_query,
    page_query,
    record_query,
)
from app.domains.connectors.providers.salesforce.state import (
    PassState,
    Task,
    start_delta,
    start_full,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
)

_MAX_PAGE_SIZE = 200
_IDS_PER_PAGE = 200
_MAX_CACHED_CONNECTIONS = 8
_TEXTS_SECONDS = 900
# Long enough for the many calls at the end of one run, too short to serve the next one.
_PEOPLE_SECONDS = 240
_NO_ID = "00000000-0000-0000-0000-000000000000"


@dataclass
class _OrgView:
    """Permissions and people of one org, read once for a group refresh."""

    plans: dict[str, ObjectPlan]
    snapshot: AccessSnapshot
    directory: Directory = field(default_factory=Directory)
    emails: dict[str, str] | None = None


class SalesforceConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # Texts of the newest page of a connection. The engine asks for each text right after
        # the page; one request per record would use up the customer's daily allowance.
        self._texts: ScopedMemory[dict[str, bytes]] = ScopedMemory(
            max_entries=_MAX_CACHED_CONNECTIONS, ttl_seconds=_TEXTS_SECONDS
        )
        # The engine asks for members of a few groups at a time.
        self._views: ScopedMemory[_OrgView] = ScopedMemory(
            max_entries=_MAX_CACHED_CONNECTIONS, ttl_seconds=_PEOPLE_SECONDS
        )

    # -- passes -----------------------------------------------------------------------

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
        config = self._begin(decrypted_credential)
        async with SalesforceClient(config, self._transport) as client:
            state = PassState.from_cursor(cursor)
            if state is None or state.mode != "full":
                # An own page without items: every later cursor then holds the start time.
                plans, _ = await load_plans(client, config, await resolve_objects(client, config))
                started = start_full(plans, config.history_months, datetime.now(UTC))
                return ItemPage(items=[], next_cursor=started.to_cursor(), has_more=True)
            if state.task is None:
                return ItemPage(items=[])
            rendered, following = await self._records_page(
                client, config, state, state.task, page_size, organization_id, connection_id
            )
        self._remember(decrypted_credential, rendered)
        return ItemPage(
            items=[entry.item for entry in rendered],
            next_cursor=following.to_cursor(),
            has_more=True,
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
        config = self._begin(decrypted_credential)
        async with SalesforceClient(config, self._transport) as client:
            state = PassState.from_cursor(cursor)
            if state is None or state.mode != "delta":
                plans, _ = await load_plans(client, config, await resolve_objects(client, config))
                state = start_delta(state, plans, config.history_months, datetime.now(UTC))
                if state is None:
                    return DeltaPage(full_pass_needed=True)
                return DeltaPage(next_cursor=state.to_cursor(), has_more=True)
            task = state.task
            if task is None:
                return DeltaPage(next_cursor=state.finished().to_cursor())
            if task.kind == "records":
                rendered, following = await self._records_page(
                    client, config, state, task, page_size, organization_id, connection_id
                )
                self._remember(decrypted_credential, rendered)
                items = [
                    DeltaItem(provider_item_id=entry.item.provider_item_id, item=entry.item)
                    for entry in rendered
                ]
            elif task.kind == "deleted":
                deletions = await _deleted_page(client, state, task)
                if deletions is None:
                    return DeltaPage(full_pass_needed=True)
                removed, following = deletions
                items = _deletions(removed)
            else:
                removed, following = await _gone_page(client, state, task)
                items = _deletions(removed)
        return DeltaPage(items=items, next_cursor=following.to_cursor(), has_more=True)

    def _begin(self, credential: dict) -> SalesforceConfig:
        """Settings for a page; permissions kept from an earlier run are forgotten."""
        self._views.pop(credential, "view")
        return SalesforceConfig.parse(credential)

    async def _records_page(
        self,
        client: SalesforceClient,
        config: SalesforceConfig,
        state: PassState,
        task: Task,
        page_size: int,
        organization_id: str,
        connection_id: str,
    ) -> tuple[list[RenderedRecord], PassState]:
        plan = state.plans[task.object_name]
        limit = max(1, min(page_size, _MAX_PAGE_SIZE))
        records = await client.query(
            page_query(plan, since=task.since_time, after=state.after, limit=limit)
        )
        rendered = await _render(
            client,
            config,
            plan,
            records,
            organization_id=organization_id,
            connection_id=connection_id,
        )
        languages = {str(record["Language"]) for record in records if plan.is_article}
        after = _next_id(records, state.after, limit)
        return rendered, state.moved(after=after, languages=languages)

    # -- text -------------------------------------------------------------------------

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        page = self._texts.get(decrypted_credential, "page") or {}
        known = page.get(provider_item_id)
        if known is None:
            known = await self._read_one(provider_item_id, decrypted_credential)
        return None if known is None else (known, "record.txt", "text/plain")

    async def _read_one(self, provider_item_id: str, credential: dict) -> bytes | None:
        name, _, rest = provider_item_id.partition(":")
        record_id, _, language = rest.partition(":")
        config = SalesforceConfig.parse(credential)
        async with SalesforceClient(config, self._transport) as client:
            view = await self._view(client, config, credential)
            if name not in view.plans:
                raise ConnectorContentError("Salesforce item is not part of the chosen content")
            plan = view.plans[name]
            records = await client.query(record_query(plan, record_id, language))
        if not records:
            return None
        # Only the text is used; the access of the item was stored with the item.
        entry = render_record(
            plan,
            records[0],
            (),
            organization_id=_NO_ID,
            connection_id=_NO_ID,
            origin=config.origin,
        )
        return entry.content

    def _remember(self, credential: dict, rendered: list[RenderedRecord]) -> None:
        texts = {entry.item.provider_item_id: entry.content for entry in rendered}
        self._texts.put(credential, "page", texts)

    # -- people -----------------------------------------------------------------------

    async def _view(
        self, client: SalesforceClient, config: SalesforceConfig, credential: dict
    ) -> _OrgView:
        view = self._views.get(credential, "view")
        if view is None:
            plans, snapshot = await load_plans(
                client, config, await resolve_objects(client, config)
            )
            view = _OrgView(plans, snapshot)
            self._views.put(credential, "view", view)
        return view

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        # The answer to the sign-in names the person, so no call is needed.
        return own_account(sign_in, instance_url=decrypted_credential.get("instance_url"))

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """People of the groups, from permissions read in this run.

        A group made under other fields or sharing rules gets no members: its text may hold a
        field that a new reader must not see. The next sync gives those items new groups.
        """
        self._texts.pop(decrypted_credential, "page")
        config = SalesforceConfig.parse(decrypted_credential)
        async with SalesforceClient(config, self._transport) as client:
            view = await self._view(client, config, decrypted_credential)
            current = {
                group_id: reference
                for group_id in group_ids
                if (reference := GroupReference.parse(group_id)) is not None
                and reference.object_name in view.plans
                and view.plans[reference.object_name].digest == reference.digest
            }
            await extend_directory(
                client,
                view.directory,
                [str(r.principal_id) for r in current.values() if r.kind == "group"],
            )
            if view.emails is None:
                readers = {user for name in view.plans for user in view.snapshot.readers(name)}
                view.emails = await load_emails(client, readers)
        people = {
            group_id: group_people(
                reference,
                view.plans[reference.object_name].sharing,
                view.snapshot,
                view.directory,
            )
            for group_id, reference in current.items()
        }
        emails = view.emails
        return [
            GroupMembers(
                group_id=group_id,
                members=tuple(
                    AccessPrincipal.user(user, emails.get(user))
                    for user in sorted(people.get(group_id, ()))
                ),
            )
            for group_id in group_ids
        ]


async def _render(
    client: SalesforceClient,
    config: SalesforceConfig,
    plan: ObjectPlan,
    records: list[dict[str, Any]],
    *,
    organization_id: str,
    connection_id: str,
) -> list[RenderedRecord]:
    ids = [checked_id(record.get("Id")) for record in records]
    shares = await load_shares(client, plan.name, ids) if plan.sharing == SHARING_PRIVATE else {}
    return [
        render_record(
            plan,
            record,
            shares.get(record_id, ()),
            organization_id=organization_id,
            connection_id=connection_id,
            origin=config.origin,
        )
        for record_id, record in zip(ids, records, strict=True)
    ]


async def _deleted_page(
    client: SalesforceClient, state: PassState, task: Task
) -> tuple[list[str], PassState] | None:
    """Items of deleted records; None when Salesforce no longer knows all of them."""
    plan = state.plans[task.object_name]
    start = task.since_time or parse_time(state.started_at)
    source = plan.article_parent if plan.is_article else plan.name
    answer = await client.deleted(source, start, parse_time(state.started_at))
    try:
        available_from = parse_time(answer.get("earliestDateAvailable"))
        covered_until = parse_time(answer.get("latestDateCovered"))
    except ValueError:
        raise ConnectorProviderUnavailableError("Salesforce deletion list is incomplete") from None
    if available_from > start:
        return None
    ids = [checked_id(entry.get("id")) for entry in answer["deletedRecords"]]
    until = min(covered_until, parse_time(state.deletions_until))
    following = replace(state.moved(after=None), deletions_until=until.isoformat())
    return _item_ids(plan.name, ids, state.languages), following


async def _gone_page(
    client: SalesforceClient, state: PassState, task: Task
) -> tuple[list[str], PassState]:
    """Articles that are no longer published."""
    plan = state.plans[task.object_name]
    rows = await client.query(
        id_query(plan.article_parent, since=task.since_time, after=state.after, limit=_IDS_PER_PAGE)
    )
    ids = [checked_id(row.get("Id")) for row in rows]
    online = {
        f"{plan.name}:{row['KnowledgeArticleId']}:{row['Language']}"
        for row in (await client.query(online_query(plan, ids)) if ids else ())
    }
    removed = [item for item in _item_ids(plan.name, ids, state.languages) if item not in online]
    return removed, state.moved(after=_next_id(rows, state.after, _IDS_PER_PAGE))


def _item_ids(name: str, ids: list[str], languages: tuple[str, ...]) -> list[str]:
    if not name.endswith(ARTICLE_SUFFIX):
        return [f"{name}:{record_id}" for record_id in ids]
    return [f"{name}:{record_id}:{language}" for record_id in ids for language in languages]


def _deletions(item_ids: list[str]) -> list[DeltaItem]:
    return [DeltaItem(provider_item_id=item_id, is_deleted=True) for item_id in item_ids]


def _next_id(records: list[dict[str, Any]], after: str, limit: int) -> str | None:
    """Where the next page starts; None after the last one."""
    if len(records) < limit:
        return None
    last = checked_id(records[-1].get("Id"))
    if last == after:
        raise ConnectorProviderUnavailableError("Salesforce paging does not move on")
    return last
