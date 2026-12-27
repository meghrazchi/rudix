"""DocuSign adapter: completed envelopes and their documents.

A full pass lists every envelope completed within the chosen history. A delta lists the envelopes
whose status changed since the last run. Single envelopes are read once, never polled.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.docusign import account as api
from app.domains.connectors.providers.docusign.access import envelope_access
from app.domains.connectors.providers.docusign.client import (
    DocuSignClient,
    DocuSignNotFoundError,
    DocuSignRequestError,
    docusign_client,
    token_mark,
)
from app.domains.connectors.providers.docusign.config import Settings, parse_settings
from app.domains.connectors.providers.docusign.normalizer import (
    DOCUMENT_PREFIX,
    ENVELOPE_PREFIX,
    NO_TIME,
    ItemRef,
    Scope,
    documents_of,
    envelope_id_of,
    envelope_items,
    envelope_text,
    is_live,
    parse_item_id,
    timestamp,
)
from app.domains.connectors.providers.docusign.state import SyncState
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
)

# Each envelope costs one more call for its recipients, so pages stay small.
PAGE_SIZE = 20


class _Session:
    """One call's client, account, and settings."""

    def __init__(self, client: DocuSignClient, account: api.Account, settings: Settings) -> None:
        self.client = client
        self.account = account
        self.settings = settings
        self.origin = f"{account.account_id}/{account.user_id}/{settings.history_months}"


class DocuSignAdapter(ConnectorProviderAdapter):
    # The listing is a search with positions: an envelope can slip through while it is read.
    listing_may_omit = True

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._accounts: ScopedMemory[api.Account] = ScopedMemory()
        self._pauses: ScopedMemory[float] = ScopedMemory(ttl_seconds=3600)
        # Texts of envelopes just listed, so that storing them asks nothing again.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=2000)
        # A page that is asked for again must not poll its envelopes again: DocuSign allows one
        # such call per envelope in 15 minutes.
        self._recipients: ScopedMemory[dict[str, Any]] = ScopedMemory(
            max_entries=500, ttl_seconds=900
        )

    @asynccontextmanager
    async def _open(self, credential: dict[str, Any]) -> AsyncIterator[_Session]:
        settings = parse_settings(credential)
        async with docusign_client(credential, self._pauses, self._transport) as client:
            key = (token_mark(credential), settings.account_id)
            account = self._accounts.get(credential, key)
            if account is None:
                account = api.choose_account(await client.user_info(), settings.account_id)
                self._accounts.put(credential, key, account)
            yield _Session(client, account, settings)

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
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._open(decrypted_credential) as session:
            state = SyncState.from_cursor(cursor)
            if state is None or state.origin != session.origin:
                state = SyncState(session.origin, _now().isoformat())
            # The last request is empty: its cursor, which the next delta starts from, then
            # knows the whole pass.
            if state.done:
                return ItemPage(items=[])
            page = await api.list_completed(
                session.client,
                session.account,
                oldest=session.settings.oldest(state.started),
                start=state.start,
                count=_count(page_size),
            )
            items: list[NormalizedExternalItem] = []
            for envelope in page.envelopes:
                if is_live(envelope):
                    items += await self._read(session, decrypted_credential, scope, envelope)
                    state.note(envelope)
        state.advance(page.following)
        return ItemPage(items=items, next_cursor=state.to_cursor(), has_more=True)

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
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._open(decrypted_credential) as session:
            state = SyncState.from_cursor(cursor)
            if state is None or state.origin != session.origin:
                # Another person, account, or history: changes alone do not say what has to go.
                return DeltaPage(full_pass_needed=True)
            if state.done:
                state = state.next_run(_now())
            page = await api.list_changed(
                session.client,
                session.account,
                since=datetime.fromisoformat(state.since),
                start=state.start,
                count=_count(page_size),
            )
            changes: list[DeltaItem] = []
            for envelope in page.envelopes:
                if not state.was_read(envelope):
                    changes += await self._change(session, decrypted_credential, scope, envelope)
                state.note(envelope)
        state.advance(page.following)
        return DeltaPage(items=changes, next_cursor=state.to_cursor(), has_more=not state.done)

    async def _change(
        self,
        session: _Session,
        credential: dict[str, Any],
        scope: Scope,
        envelope: dict[str, Any],
    ) -> list[DeltaItem]:
        if is_live(envelope):
            items = await self._read(session, credential, scope, envelope)
            return [DeltaItem(item.provider_item_id, item=item) for item in items]
        envelope_id = envelope_id_of(envelope)
        gone = [f"{DOCUMENT_PREFIX}{envelope_id}:{n}" for n in documents_of(envelope) or {}]
        return [
            DeltaItem(item_id, is_deleted=True)
            for item_id in (f"{ENVELOPE_PREFIX}{envelope_id}", *gone)
        ]

    async def _recipients_of(
        self, session: _Session, credential: dict[str, Any], envelope: dict[str, Any]
    ) -> dict[str, Any] | None:
        """None when DocuSign refuses to name the recipients of this envelope."""
        envelope_id = envelope_id_of(envelope)
        key = (session.origin, envelope_id, envelope.get("statusChangedDateTime"))
        known = self._recipients.get(credential, key)
        if known is None:
            try:
                known = await api.recipients_of(session.client, session.account, envelope_id)
            except (ConnectorPermissionError, DocuSignRequestError):
                return None
            self._recipients.put(credential, key, known)
        return known

    async def _read(
        self,
        session: _Session,
        credential: dict[str, Any],
        scope: Scope,
        envelope: dict[str, Any],
    ) -> list[NormalizedExternalItem]:
        """The envelope's items; none when it disappeared since it was listed."""
        try:
            recipients = await self._recipients_of(session, credential, envelope)
        except DocuSignNotFoundError:
            return []
        text = envelope_text(envelope, recipients)
        self._texts.put(credential, envelope_id_of(envelope), text)
        access = envelope_access(session.account, envelope, recipients)
        return envelope_items(scope, envelope, text, access)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        ref = parse_item_id(provider_item_id)
        if ref is None:
            return None
        if ref.document_id is None:
            text = self._texts.get(decrypted_credential, ref.envelope_id)
            if text is None:
                text = await self._read_text(decrypted_credential, ref.envelope_id)
            return text.encode("utf-8"), "envelope.txt", "text/plain"
        async with self._open(decrypted_credential) as session:
            try:
                content = await api.download_document(
                    session.client, session.account, ref.envelope_id, ref.document_id
                )
            except ConnectorPermissionError as exc:
                raise ConnectorContentError("DocuSign does not hand out this document") from exc
        return None if content is None else (content, "document.pdf", "application/pdf")

    async def _read_text(self, credential: dict[str, Any], envelope_id: str) -> str:
        async with self._open(credential) as session:
            for envelope in await api.envelopes_by_id(
                session.client, session.account, [envelope_id]
            ):
                if envelope_id_of(envelope) == envelope_id and is_live(envelope):
                    recipients = await self._recipients_of(session, credential, envelope)
                    return envelope_text(envelope, recipients)
        raise DocuSignNotFoundError("DocuSign envelope no longer exists")

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        refs = {item.provider_item_id: parse_item_id(item.provider_item_id) for item in items}
        wanted = sorted({ref.envelope_id for ref in refs.values() if ref is not None})
        if not wanted:
            return set()
        async with self._open(decrypted_credential) as session:
            listed = await api.envelopes_by_id(session.client, session.account, wanted)
            found = {envelope_id_of(envelope): envelope for envelope in listed}
            oldest = session.settings.oldest(_now())
            gone: set[str] = set()
            for envelope_id in wanted:
                envelope: dict[str, Any] | None = found.get(envelope_id)
                if envelope is None:
                    try:
                        envelope = await _confirm(session, envelope_id)
                    except DocuSignRequestError:
                        continue  # unclear: it stays until DocuSign says more
                gone |= {
                    item_id
                    for item_id, ref in refs.items()
                    if ref is not None
                    and ref.envelope_id == envelope_id
                    and _is_gone(ref, envelope, oldest)
                }
        return gone


def _now() -> datetime:
    return datetime.now(UTC)


def _count(page_size: int) -> int:
    return max(1, min(page_size, PAGE_SIZE))


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


async def _confirm(session: _Session, envelope_id: str) -> dict[str, Any] | None:
    """An envelope the search does not know, or None when it cannot be opened any more."""
    try:
        envelope = await api.one_envelope(session.client, session.account, envelope_id)
    except (DocuSignNotFoundError, ConnectorPermissionError):
        return None
    # DocuSign still opens an envelope by id after it left the recycle bin; it has no folder then.
    return None if envelope.get("folders") == [] else envelope


def _is_gone(ref: ItemRef, envelope: dict[str, Any] | None, oldest: datetime) -> bool:
    if envelope is None or not is_live(envelope):
        return True
    completed = timestamp(envelope.get("completedDateTime"))
    if NO_TIME < completed < oldest:
        return True
    documents = documents_of(envelope)
    return (
        ref.document_id is not None and documents is not None and ref.document_id not in documents
    )
