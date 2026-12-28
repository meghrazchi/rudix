"""Which documents can more people reach than one team? (R19-06)

Over-shared means one of:

- everybody in the organization may open it: it lies in an ``org_wide`` collection, or in no
  collection while its connector (if any) has no access list, as the policy engine decides;
- an answer or a conversation that cites it is shared by a link that still works;
- a bot channel is mapped to it or to one of its collections.

One bounded query per rule for a batch of documents, all scoped to the organization.
"""

from __future__ import annotations

from collections.abc import Collection as Ids
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.bots.services.channel_scopes import parse_installation_config
from app.models.answer_share import AnswerShare
from app.models.authorization import SourceAclMapping
from app.models.bot import BotInstallation
from app.models.chat import ChatMessage
from app.models.chat_share import ChatShare
from app.models.citation import Citation
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ExternalItem
from app.models.document import Document

_MAX_INSTALLATIONS = 200


async def _organization_wide(
    session: AsyncSession, organization_id: UUID, ids: Ids[UUID]
) -> set[UUID]:
    in_open_collection = exists().where(
        CollectionDocument.document_id == Document.id,
        Collection.id == CollectionDocument.collection_id,
        Collection.organization_id == organization_id,
        Collection.access_policy == "org_wide",
        Collection.is_archived.is_(False),
    )
    in_any_collection = exists().where(CollectionDocument.document_id == Document.id)
    has_access_list = exists().where(
        ExternalItem.id == Document.connector_external_item_id,
        SourceAclMapping.connector_connection_id == ExternalItem.connection_id,
        SourceAclMapping.organization_id == organization_id,
        SourceAclMapping.acl_effect == "allow",
        SourceAclMapping.is_active.is_(True),
    )
    rows = await session.execute(
        select(Document.id).where(
            Document.organization_id == organization_id,
            Document.id.in_(ids),
            or_(in_open_collection, and_(~in_any_collection, ~has_access_list)),
        )
    )
    return set(rows.scalars().all())


async def _shared_by_link(
    session: AsyncSession, organization_id: UUID, ids: Ids[UUID], now: datetime
) -> set[UUID]:
    found: set[UUID] = set()
    for share, joined in (
        (AnswerShare, AnswerShare.chat_message_id == Citation.chat_message_id),
        (
            ChatShare,
            ChatShare.chat_session_id
            == select(ChatMessage.chat_session_id)
            .where(ChatMessage.id == Citation.chat_message_id)
            .scalar_subquery(),
        ),
    ):
        rows = await session.execute(
            select(Citation.document_id)
            .distinct()
            .join(share, joined)
            .where(
                Citation.document_id.in_(ids),
                share.organization_id == organization_id,
                share.is_revoked.is_(False),
                or_(share.expires_at.is_(None), share.expires_at > now),
            )
        )
        found.update(rows.scalars().all())
    return found


async def _in_bot_channels(
    session: AsyncSession, organization_id: UUID, ids: Ids[UUID]
) -> set[UUID]:
    configs = await session.execute(
        select(BotInstallation.config_json)
        .where(
            BotInstallation.organization_id == organization_id,
            BotInstallation.status == "enabled",
        )
        .order_by(BotInstallation.id)
        .limit(_MAX_INSTALLATIONS)
    )
    documents: set[UUID] = set()
    collections: set[UUID] = set()
    for config in configs.scalars().all():
        for scope in parse_installation_config(config).channel_scopes:
            documents.update(scope.document_ids)
            collections.update(scope.collection_ids)
    found = documents.intersection(ids)
    if collections:
        rows = await session.execute(
            select(CollectionDocument.document_id)
            .join(Collection, Collection.id == CollectionDocument.collection_id)
            .where(
                CollectionDocument.document_id.in_(ids),
                CollectionDocument.collection_id.in_(collections),
                Collection.organization_id == organization_id,
            )
        )
        found.update(rows.scalars().all())
    return found


async def over_shared_documents(
    session: AsyncSession,
    *,
    organization_id: UUID,
    document_ids: Ids[UUID],
    now: datetime | None = None,
) -> set[UUID]:
    if not document_ids:
        return set()
    current = now or datetime.now(UTC)
    return (
        await _organization_wide(session, organization_id, document_ids)
        | await _shared_by_link(session, organization_id, document_ids, current)
        | await _in_bot_channels(session, organization_id, document_ids)
    )
