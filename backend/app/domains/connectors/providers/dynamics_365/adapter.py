"""Microsoft Dynamics 365 connector adapter (Dataverse Web API, read-only).

Full pass: get the change link of each table, then list every record. Delta: the change link
(or the modification time) and new notes. A finished day asks for a full pass, because not
everything that takes a text away is reported. See ``docs/connectors/dynamics_365.md``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import httpx

from app.domains.connectors.providers.dynamics_365.access import group_people
from app.domains.connectors.providers.dynamics_365.client import (
    TOKEN_SECONDS,
    DynamicsClient,
    checked_id,
    dynamics_client,
)
from app.domains.connectors.providers.dynamics_365.config import Settings, parse_settings
from app.domains.connectors.providers.dynamics_365.directory import (
    Directory,
    check_readable,
    load_directory,
)
from app.domains.connectors.providers.dynamics_365.normalizer import (
    RenderedRecord,
    item_id,
    render_record,
)
from app.domains.connectors.providers.dynamics_365.reading import (
    FoundIds,
    changes_page,
    listed_page,
    mark_page,
    noted_page,
    read_records,
)
from app.domains.connectors.providers.dynamics_365.state import (
    PassState,
    is_listing_due,
    start_delta,
    start_full,
)
from app.domains.connectors.providers.dynamics_365.tables import Plan, load_plans
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
)

_RECORDS_PER_PAGE = 50
_MAX_CONNECTIONS = 8
_TEXTS_SECONDS = 900
# Long enough for the calls at the end of one run, too short to serve the next one.
_PEOPLE_SECONDS = 240
_NO_ID = "00000000-0000-0000-0000-000000000000"


@dataclass(frozen=True)
class _View:
    plans: dict[str, Plan]
    directory: Directory


@dataclass(frozen=True)
class _Step:
    """What one page brought."""

    rendered: list[RenderedRecord]
    removed: list[str]
    state: PassState


class DynamicsConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._tokens: ScopedMemory[str] = ScopedMemory(
            max_entries=_MAX_CONNECTIONS * 8, ttl_seconds=TOKEN_SECONDS
        )
        # Texts of the newest page of a connection; the engine asks for them right after it.
        self._texts: ScopedMemory[dict[str, RenderedRecord]] = ScopedMemory(
            max_entries=_MAX_CONNECTIONS, ttl_seconds=_TEXTS_SECONDS
        )
        # The engine asks for the members of a few groups at a time.
        self._views: ScopedMemory[_View] = ScopedMemory(
            max_entries=_MAX_CONNECTIONS, ttl_seconds=_PEOPLE_SECONDS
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
        settings = self._begin(decrypted_credential)
        async with self._client(settings, decrypted_credential) as client:
            state = PassState.from_cursor(cursor)
            if state is None or state.mode != "full" or state.signature != settings.signature:
                await check_readable(client)
                plans = await load_plans(client, settings)
                state = start_full(
                    plans, settings.signature, settings.history_months, datetime.now(UTC)
                )
                # An own page without items: every later cursor then holds the start time.
                return ItemPage(items=[], next_cursor=state.to_cursor(), has_more=True)
            if state.task is None:
                return ItemPage(items=[])
            step = await self._step(
                client, settings, state, page_size, organization_id, connection_id
            )
        assert step is not None  # only a change link can end
        self._remember(decrypted_credential, step.rendered)
        return ItemPage(
            items=[entry.item for entry in step.rendered],
            next_cursor=step.state.to_cursor(),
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
        settings = self._begin(decrypted_credential)
        async with self._client(settings, decrypted_credential) as client:
            state = PassState.from_cursor(cursor)
            if state is None or state.mode != "delta" or state.task is None:
                plans = await load_plans(client, settings)
                state = start_delta(state, plans, settings.signature, datetime.now(UTC))
                if state is None:
                    return DeltaPage(full_pass_needed=True)
            elif state.signature != settings.signature:
                return DeltaPage(full_pass_needed=True)
            step = await self._step(
                client, settings, state, page_size, organization_id, connection_id
            )
        if step is None or any(
            is_too_much_missing(count, step.state.known.get(kind, 0))
            for kind, count in step.state.gone.items()
        ):
            return DeltaPage(full_pass_needed=True)
        self._remember(decrypted_credential, step.rendered)
        done = step.state.task is None
        return DeltaPage(
            items=[
                *(
                    DeltaItem(provider_item_id=entry.item.provider_item_id, item=entry.item)
                    for entry in step.rendered
                ),
                *(DeltaItem(provider_item_id=name, is_deleted=True) for name in step.removed),
            ],
            next_cursor=step.state.to_cursor(),
            has_more=not done,
            full_pass_needed=done and is_listing_due(step.state, datetime.now(UTC)),
        )

    def _begin(self, credential: dict) -> Settings:
        """Settings for a page; people kept from an earlier run are forgotten."""
        self._views.pop(credential, "view")
        return parse_settings(credential)

    def _client(self, settings: Settings, credential: dict) -> Any:
        return dynamics_client(settings.sign_in, self._tokens, credential, self._transport)

    async def _step(
        self,
        client: DynamicsClient,
        settings: Settings,
        state: PassState,
        page_size: int,
        organization_id: str,
        connection_id: str,
    ) -> _Step | None:
        """One page of the current task; None when a change link has ended."""
        assert state.task is not None
        task, kind = state.task
        limit = max(1, min(page_size, _RECORDS_PER_PAGE))
        removed: list[str] = []
        if not state.pending:
            found: FoundIds | None
            if task == "mark":
                found = await mark_page(client, state, kind)
            elif task == "changes":
                found = await changes_page(client, state, kind)
            elif task == "notes":
                found = await noted_page(client, state, limit=limit)
            else:
                found = await listed_page(
                    client, state, kind, limit=limit, modified_only=task == "modified"
                )
            if found is None:
                return None
            if found.following is not None and found.following == state.following:
                raise ConnectorProviderUnavailableError("Dynamics 365 sent the same page again.")
            if found.delta_query is not None:
                state = replace(state, links={**state.links, kind: found.delta_query})
            removed = [item_id(kind, record_id) for record_id in found.gone]
            state = replace(state, pending=found.ids, following=found.following)
        batch, rest = state.pending[:limit], state.pending[limit:]
        rendered: list[RenderedRecord] = []
        for name in sorted({entry[0] for entry in batch}):
            ids = list(dict.fromkeys(record_id for entry, record_id in batch if entry == name))
            records = await read_records(client, state.plans, name, ids, state.cutoff)
            rendered += [
                render_record(
                    state.plans[name],
                    records[record_id],
                    organization_id=organization_id,
                    connection_id=connection_id,
                    origin=settings.sign_in.origin,
                )
                for record_id in ids
                if record_id in records
            ]
            if task == "list":
                state = state.counted("known", name, len(records))
            elif task != "notes":
                # Changed, and not there any more: deleted, unpublished, or out of reach.
                removed += [item_id(name, entry) for entry in ids if entry not in records]
        if task != "list":
            state = state.counted("gone", kind, len(removed))
        return _Step(rendered, removed, state.moved(state.following, rest))

    # -- text -------------------------------------------------------------------------

    async def download_file_content(
        self, *, provider_item_id: str, mime_type: str | None, decrypted_credential: dict
    ) -> tuple[bytes, str, str] | None:
        page = self._texts.get(decrypted_credential, "page") or {}
        entry = page.get(provider_item_id) or await self._read_one(
            provider_item_id, decrypted_credential
        )
        if entry is None:
            return None
        return Download(entry.content, "record.txt", "text/plain", entry.access)

    async def _read_one(self, provider_item_id: str, credential: dict) -> RenderedRecord | None:
        kind, _, given = provider_item_id.partition(":")
        settings = parse_settings(credential)
        if kind not in settings.content:
            raise ConnectorContentError("This Dynamics 365 record is not part of the content.")
        record_id = checked_id(given)
        async with self._client(settings, credential) as client:
            plans = await load_plans(client, settings)
            records = await read_records(client, plans, kind, [record_id], None)
        if record_id not in records:
            return None
        return render_record(
            plans[kind],
            records[record_id],
            organization_id=_NO_ID,
            connection_id=_NO_ID,
            origin=settings.sign_in.origin,
        )

    def _remember(self, credential: dict, rendered: list[RenderedRecord]) -> None:
        texts = {entry.item.provider_item_id: entry for entry in rendered}
        self._texts.put(credential, "page", texts)

    # -- people -----------------------------------------------------------------------

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        """People of the groups, from roles read in this run.

        Every group is worked out from complete lists, so a group that is not known (any more)
        really has no members; a list that cannot be read fails the call as a whole.
        """
        self._texts.pop(decrypted_credential, "page")
        settings = parse_settings(decrypted_credential)
        view = self._views.get(decrypted_credential, "view")
        if view is None:
            async with self._client(settings, decrypted_credential) as client:
                plans = await load_plans(client, settings)
                directory = await load_directory(
                    client,
                    sorted({plan.read_privilege for plan in plans.values()}),
                    trust_all_emails=settings.trust_user_emails,
                )
            view = _View(plans, directory)
            self._views.put(decrypted_credential, "view", view)
        people = view.directory.people
        return [
            GroupMembers(
                group_id=group_id,
                members=tuple(
                    AccessPrincipal.user(user, people[user])
                    for user in sorted(group_people(group_id, view.plans, view.directory))
                ),
            )
            for group_id in group_ids
        ]
