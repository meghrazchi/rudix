"""Provider adapter interface and error taxonomy for the connector sync engine."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.workers.base_task import PermanentTaskError, TransientTaskError

if TYPE_CHECKING:
    # The SDK package imports this module.
    from app.domains.connectors.sdk.models import ExternalSource


class ConnectorAuthError(PermanentTaskError):
    """OAuth token invalid or revoked; connection must be re-authorized."""


class ConnectorPermissionError(PermanentTaskError):
    """Caller lacks permission to read a source or item."""


class ConnectorContentError(PermanentTaskError):
    """Item content is unreadable or unsupported; skip item but continue sync."""


class ConnectorRateLimitError(TransientTaskError):
    """Provider responded with 429; retry after the given delay."""

    def __init__(self, message: str, *, retry_after_seconds: int | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds or 60


class ConnectorProviderUnavailableError(TransientTaskError):
    """Provider returned 5xx or timed out; retry with backoff."""


class ConnectorIngestionError(TransientTaskError):
    """Downstream ingestion step (e.g. embedding) failed transiently."""


class ConnectorAdapterNotFoundError(PermanentTaskError):
    """No sync adapter is registered for the requested provider key."""


@dataclass
class ItemPage:
    items: list[NormalizedExternalItem]
    next_cursor: dict | None = None
    has_more: bool = False


@dataclass
class DeltaItem:
    provider_item_id: str
    is_deleted: bool = False
    permission_revoked: bool = False
    item: NormalizedExternalItem | None = None


@dataclass
class DeltaPage:
    items: list[DeltaItem] = field(default_factory=list)
    next_cursor: dict | None = None
    has_more: bool = False
    # Set on the last page when changes alone cannot show everything that was removed (a lost
    # cursor, changed settings): the next run is a full pass.
    full_pass_needed: bool = False


@dataclass(frozen=True)
class MissingItem:
    """A stored item that a full pass did not list."""

    provider_item_id: str
    item_type: str
    provider_parent_id: str | None = None


class Download(tuple[bytes, str, str]):
    """(content, filename, mime type) with who may read it, as the source said when the text
    was read. The engine then stores what both the listing and this allow, so a text that was
    restricted in between does not reach the readers from before."""

    access: ItemAccess

    def __new__(cls, content: bytes, filename: str, mime_type: str, access: ItemAccess) -> Download:
        download = super().__new__(cls, (content, filename, mime_type))
        download.access = access
        return download


@dataclass
class SourcePage:
    """Selectable sources; ``next_cursor`` is None on the last page."""

    sources: list[ExternalSource] = field(default_factory=list)
    next_cursor: str | None = None


class ConnectorProviderAdapter(ABC):
    """Abstract base for provider-specific sync adapters.

    Each adapter is stateless; all I/O context (connection, decrypted credential,
    source config) is passed per-call so adapters can be reused across organizations.
    """

    # On for a provider whose full listing is not a complete inventory, such as a search: the
    # engine then removes a missing item only when ``find_gone`` confirms it.
    listing_may_omit: ClassVar[bool] = False
    # The id of an item is not enough to read it: ``download_file_content`` also takes
    # ``metadata``, the metadata of the item as it was listed, kept with the stored item.
    download_needs_metadata: ClassVar[bool] = False
    # On for a provider that does not report every changed permission: incremental runs then ask
    # ``fetch_item_access`` about a limited number of stored items, longest unchecked first.
    rechecks_access: ClassVar[bool] = False

    @abstractmethod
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
        """Full-sync page fetch.  Return all items visible to the credential."""

    @abstractmethod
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
        """Incremental-sync page fetch.  Return only items changed since cursor."""

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        """Which of the items a full pass did not list are gone; see ``listing_may_omit``.

        Read each one by id. Gone means deleted, in the trash, not shared any more, or outside
        of what is chosen now. Leave out an item when the answer is unclear; raise when the
        source does not answer, and the run asks again later.
        """
        return {item.provider_item_id for item in items}

    def key_expires_at(self, credential: dict) -> datetime | None:
        """Optional: when a key or token an admin typed in ends, if the key itself says so.

        The admins are told before. Called with a key the source just accepted.
        """
        return None

    async def fetch_attachments(
        self,
        *,
        provider_item_id: str,
        decrypted_credential: dict,
    ) -> list[NormalizedExternalItem]:
        """Optional: return attachment items for the given parent item."""
        return []

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        """Download raw file bytes for a file/attachment item.

        Returns (content_bytes, filename, resolved_mime_type) or None if the item
        is not downloadable (e.g. it is a folder, comment, or unsupported format).
        Implementations should map provider-native formats (e.g. Google Docs) to a
        supported MIME type (application/pdf or text/plain) before returning.
        An adapter that reads the item again returns a ``Download``, which adds its readers.
        """
        return None

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        """Optional: the people of the groups named in ``ItemAccess.readers``.

        Called at the end of every sync run, without an open transaction. Leave out a group
        that could not be read: its stored members stay. Return a deleted group with no
        members: nobody keeps access through it.
        """
        return []

    async def fetch_item_access(
        self,
        *,
        provider_item_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> dict[str, ItemAccess]:
        """Optional: who can read these stored items now; see ``rechecks_access``.

        Return ``ItemAccess.unknown()`` for an item that is hidden, deleted, or unclear. Leave
        out one the source had no answer for: it keeps its readers until its next turn. Raise
        when the source does not answer at all.
        """
        return {}

    async def account_link_values(self, *, decrypted_credential: dict) -> dict[str, str]:
        """Optional: values the sign-in of a member needs from the source itself.

        They fill the ``{name}`` parts of ``ProviderAccountLink.endpoint_params``, such as the
        tenant this connection reads, and ``read_own_account`` finds them in its credential.
        Called with the credential of the connection.
        """
        return {}

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        """Optional: which account just signed in, for ``ProviderRegistration.account_link``.

        ``decrypted_credential`` holds the settings of the connection and the token of the
        member. For ``shares_grant`` it is also asked with the credential of the connection, to
        know which account that is; ``sign_in`` is empty then. ``sign_in`` is what the token answer said:
        ``account_id`` and the fields of ``token_metadata_fields``. Return the id that
        ``ItemAccess.readers`` uses for this person, from one call to the provider. Return None
        for an account that must not match: a bot or app, a blocked account, or an account of
        another workspace, site, or tenant.
        """
        return None

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Optional: what an admin can choose from (channels, repositories, projects)."""
        return SourcePage()


async def download_item(
    adapter: ConnectorProviderAdapter, item: NormalizedExternalItem, decrypted_credential: dict
) -> tuple[bytes, str, str] | None:
    """The bytes of an item as it was listed or stored."""
    more: dict[str, Any] = {}
    if getattr(adapter, "download_needs_metadata", False) is True:
        more["metadata"] = dict(item.metadata)
    return await adapter.download_file_content(
        provider_item_id=item.provider_item_id,
        mime_type=item.mime_type,
        decrypted_credential=decrypted_credential,
        **more,
    )


class SyncAdapterRegistry:
    """Maps provider keys to their concrete ConnectorProviderAdapter implementations."""

    def __init__(self) -> None:
        self._adapters: dict[str, ConnectorProviderAdapter] = {}

    def register(self, provider_key: str, adapter: ConnectorProviderAdapter) -> None:
        self._adapters[provider_key.strip().lower()] = adapter

    def get(self, provider_key: str) -> ConnectorProviderAdapter | None:
        return self._adapters.get(provider_key.strip().lower())

    def require(self, provider_key: str) -> ConnectorProviderAdapter:
        adapter = self.get(provider_key)
        if adapter is None:
            raise ConnectorAdapterNotFoundError(
                f"No sync adapter registered for provider '{provider_key}'. "
                "Register an adapter with default_sync_adapter_registry.register()."
            )
        return adapter


default_sync_adapter_registry = SyncAdapterRegistry()
