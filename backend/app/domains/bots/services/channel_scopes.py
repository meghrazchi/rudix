"""Channel scope mapping and allowed scope modes for collaboration bots (R09-04, v090-C1).

A channel mapping only ever narrows what an ask may search: the mapped Rudix user's own
permissions still apply downstream (``run_internal_query`` authorizes every document), so a
mapping can never widen access.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.bots.schemas.bots import (
    BOT_TYPED_CONFIG_KEYS,
    BotChannelScope,
    BotInstallationConfig,
    BotScopeMode,
)
from app.domains.chat.schemas.chat import ChatQueryRequest, SourceScopeRequest
from app.models.collection import Collection, CollectionDocument
from app.models.data_scope import DataScopeLabel
from app.models.document import Document

logger = get_logger("bots.channel_scopes")


def _chat_document_cap() -> int:
    """The ``ChatQueryRequest.document_ids`` cap, read from the schema so the two never drift."""
    for constraint in ChatQueryRequest.model_fields["document_ids"].metadata:
        max_length = getattr(constraint, "max_length", None)
        if isinstance(max_length, int):
            return max_length
    return 50


MAX_REQUESTED_DOCUMENT_IDS = _chat_document_cap()


class ChannelScopeValidationError(Exception):
    """A channel scope names a collection or document outside the installation's org."""

    def __init__(self, code: str, message: str, ids: list[str]) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.ids = ids


class BotScopeRejectedError(Exception):
    """An ask asked for a scope the installation does not allow."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ResolvedBotScope:
    source_scope: SourceScopeRequest | None
    document_ids: list[str] = field(default_factory=list)
    scope_mode: BotScopeMode = "all"
    channel_mapped: bool = False


def parse_installation_config(raw: dict[str, Any] | None) -> BotInstallationConfig:
    """Read the typed keys from ``config_json``; anything invalid falls back to defaults."""
    typed = {key: raw[key] for key in BOT_TYPED_CONFIG_KEYS if raw and key in raw}
    if not typed:
        return BotInstallationConfig()
    try:
        return BotInstallationConfig.model_validate(typed)
    except ValidationError:
        # Written values are validated, so this only happens after a manual database edit.
        logger.warning("bots.channel_scopes.config_invalid", keys=sorted(typed))
        return BotInstallationConfig()


def merge_installation_config(
    raw: dict[str, Any] | None, config: BotInstallationConfig
) -> dict[str, Any]:
    """Replace the typed keys in ``config_json`` and keep every free-form key."""
    preserved = {
        key: value for key, value in (raw or {}).items() if key not in BOT_TYPED_CONFIG_KEYS
    }
    return {**preserved, **config.model_dump(mode="json")}


def carry_typed_keys(previous: dict[str, Any] | None, incoming: dict[str, Any]) -> dict[str, Any]:
    """A generic config write that omits the typed keys keeps the stored ones."""
    carried = {
        key: value
        for key, value in (previous or {}).items()
        if key in BOT_TYPED_CONFIG_KEYS and key not in incoming
    }
    return {**incoming, **carried}


async def validate_scope_targets(
    session: AsyncSession,
    *,
    organization_id: UUID,
    config: BotInstallationConfig,
) -> None:
    """Every collection and document must belong to the installation's organisation."""
    collection_ids = {cid for scope in config.channel_scopes for cid in scope.collection_ids}
    document_ids = {did for scope in config.channel_scopes for did in scope.document_ids}
    if collection_ids:
        rows = await session.execute(
            select(Collection.id).where(
                Collection.id.in_(collection_ids),
                Collection.organization_id == organization_id,
            )
        )
        unknown = collection_ids - set(rows.scalars().all())
        if unknown:
            raise ChannelScopeValidationError(
                "unknown_collection",
                "One or more collections were not found in this organization.",
                sorted(str(item) for item in unknown),
            )
    if document_ids:
        rows = await session.execute(
            select(Document.id).where(
                Document.id.in_(document_ids),
                Document.organization_id == organization_id,
            )
        )
        unknown = document_ids - set(rows.scalars().all())
        if unknown:
            raise ChannelScopeValidationError(
                "unknown_document",
                "One or more documents were not found in this organization.",
                sorted(str(item) for item in unknown),
            )
    label_ids = {scope.scope_label_id for scope in config.channel_scopes if scope.scope_label_id}
    if label_ids:
        rows = await session.execute(
            select(DataScopeLabel.id).where(
                DataScopeLabel.id.in_(label_ids),
                DataScopeLabel.organization_id == organization_id,
            )
        )
        unknown = label_ids - set(rows.scalars().all())
        if unknown:
            raise ChannelScopeValidationError(
                "unknown_scope_label",
                "One or more scope labels were not found in this organization.",
                sorted(str(item) for item in unknown),
            )


def _scope_mode(source_scope: SourceScopeRequest | None, document_ids: list[str]) -> BotScopeMode:
    if source_scope is not None and source_scope.mode == "collections":
        return "collection"
    if document_ids:
        return "documents"
    return "all"


def _requested_collections(scope: SourceScopeRequest | None) -> list[str]:
    if scope is None or scope.mode != "collections":
        return []
    return list(scope.collection_ids)


def _is_unscoped(scope: SourceScopeRequest | None) -> bool:
    if scope is None:
        return True
    return scope.mode == "all" and not any(
        [
            scope.provider_keys,
            scope.connection_ids,
            scope.provider_source_ids,
            scope.external_source_ids,
            scope.external_item_ids,
            scope.collection_ids,
            scope.document_types,
            scope.sync_statuses,
        ]
    )


def _not_allowed() -> BotScopeRejectedError:
    return BotScopeRejectedError(
        "scope_not_allowed",
        "This channel is limited to its configured sources; that scope is not allowed here.",
    )


async def _documents_in_collections(
    session: AsyncSession,
    *,
    organization_id: UUID,
    document_ids: set[str],
    collection_ids: set[str],
) -> set[str]:
    try:
        doc_uuids = {UUID(item) for item in document_ids}
        col_uuids = {UUID(item) for item in collection_ids}
    except ValueError as exc:
        raise _not_allowed() from exc
    if not doc_uuids or not col_uuids:
        return set()
    rows = await session.execute(
        select(CollectionDocument.document_id)
        .join(Collection, Collection.id == CollectionDocument.collection_id)
        .where(
            CollectionDocument.document_id.in_(doc_uuids),
            CollectionDocument.collection_id.in_(col_uuids),
            Collection.organization_id == organization_id,
        )
    )
    return {str(item) for item in rows.scalars().all()}


async def _existing_documents(
    session: AsyncSession,
    *,
    organization_id: UUID,
    document_ids: list[str],
) -> list[str]:
    """The mapped documents that still exist in the organisation, in mapping order."""
    if not document_ids:
        return []
    rows = await session.execute(
        select(Document.id).where(
            Document.id.in_([UUID(item) for item in document_ids]),
            Document.organization_id == organization_id,
        )
    )
    existing = {str(item) for item in rows.scalars().all()}
    return [item for item in document_ids if item in existing]


async def _narrow_to_mapping(
    session: AsyncSession,
    *,
    organization_id: UUID,
    mapping: BotChannelScope,
    requested_scope: SourceScopeRequest | None,
    requested_document_ids: list[str],
) -> tuple[SourceScopeRequest | None, list[str]]:
    allowed_collections = [str(item) for item in mapping.collection_ids]
    allowed_documents = [str(item) for item in mapping.document_ids]
    user_collections = _requested_collections(requested_scope)
    if not _is_unscoped(requested_scope) and not user_collections:
        raise _not_allowed()
    if not set(user_collections) <= set(allowed_collections):
        raise _not_allowed()

    if not user_collections and not requested_document_ids:
        # A mapped document deleted after the mapping was saved is dropped, so one deletion
        # does not turn every ask on the channel into "document not found".
        documents = await _existing_documents(
            session, organization_id=organization_id, document_ids=allowed_documents
        )
        if not allowed_collections and not documents:
            # Fail closed: an empty mapping must never fall back to searching everything.
            raise BotScopeRejectedError(
                "channel_sources_unavailable",
                "This channel's Rudix sources are no longer available. Ask an admin to "
                "update the channel mapping.",
            )
        scope = (
            SourceScopeRequest(mode="collections", collection_ids=allowed_collections)
            if allowed_collections
            else None
        )
        return scope, documents

    outside = set(requested_document_ids) - set(allowed_documents)
    if outside:
        container = set(user_collections or allowed_collections)
        inside = await _documents_in_collections(
            session,
            organization_id=organization_id,
            document_ids=outside,
            collection_ids=container,
        )
        if outside - inside:
            raise _not_allowed()
    scope = (
        SourceScopeRequest(mode="collections", collection_ids=user_collections)
        if user_collections
        else None
    )
    return scope, list(requested_document_ids)


async def resolve_bot_scope(
    session: AsyncSession,
    *,
    organization_id: UUID,
    config_raw: dict[str, Any] | None,
    default_scope_raw: dict[str, Any] | None,
    channel_id: str | None,
    requested_scope: SourceScopeRequest | None,
    requested_document_ids: list[str],
) -> ResolvedBotScope:
    """Decide what one ask may search, or raise ``BotScopeRejectedError``."""
    # Only a channel mapping may exceed the chat request's document cap; ids a user types
    # (``--document``) keep that cap, as they did before channel mappings existed.
    if len(requested_document_ids) > MAX_REQUESTED_DOCUMENT_IDS:
        raise BotScopeRejectedError(
            "too_many_documents",
            f"A question can name at most {MAX_REQUESTED_DOCUMENT_IDS} documents.",
        )
    config = parse_installation_config(config_raw)
    mapping = config.scope_for_channel(channel_id)
    if mapping is not None:
        scope, document_ids = await _narrow_to_mapping(
            session,
            organization_id=organization_id,
            mapping=mapping,
            requested_scope=requested_scope,
            requested_document_ids=requested_document_ids,
        )
        mapped = True
    elif config.require_channel_mapping:
        raise BotScopeRejectedError(
            "channel_not_mapped",
            "This channel is not connected to any Rudix sources yet. Ask an admin to map it.",
        )
    else:
        scope = requested_scope or (
            SourceScopeRequest.model_validate(default_scope_raw) if default_scope_raw else None
        )
        document_ids = list(requested_document_ids)
        mapped = False

    mode = _scope_mode(scope, document_ids)
    if mode not in config.allowed_scope_modes:
        raise BotScopeRejectedError(
            "scope_mode_not_allowed",
            "That kind of source scope is not enabled for this Rudix bot.",
        )
    return ResolvedBotScope(
        source_scope=scope,
        document_ids=document_ids,
        scope_mode=mode,
        channel_mapped=mapped,
    )
