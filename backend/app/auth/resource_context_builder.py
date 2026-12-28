"""Batch-efficient utilities for building ResourceContext from the database — F332.

Callers pass pre-fetched or lazily-resolved DB data rather than individual ORM
queries per resource. Every public function is async and returns plain data that
the policy engine can consume without further I/O.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.access_rules import load_document_rules, load_rules
from app.auth.policy_engine import ResourceContext, ResourceType
from app.auth.source_access import source_access_by_document
from app.models.authorization import SourceAclMapping
from app.models.collection import CollectionDocument
from app.models.connector import ExternalItem

# ── Collection membership ─────────────────────────────────────────────────────


async def get_subject_accessible_collection_ids(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    user_id: UUID,
    user_roles: list[str],
) -> list[str]:
    """Return IDs of collections the user may access, scoped to the org.

    Reuses CollectionRepository access-filter logic without loading full models.
    """
    from app.domains.collections.repositories.collections import CollectionRepository

    repo = CollectionRepository()
    collections = await repo.list(
        db_session,
        organization_id=organization_id,
        user_id=user_id,
        user_roles=user_roles,
        limit=2000,
        offset=0,
    )
    return [str(c.id) for c in collections]


async def batch_get_collection_ids_for_documents(
    db_session: AsyncSession,
    *,
    document_ids: list[UUID],
) -> dict[str, list[str]]:
    """Return {doc_id_str: [collection_id_str, ...]} for a batch of documents."""
    if not document_ids:
        return {}
    result = await db_session.execute(
        select(CollectionDocument.document_id, CollectionDocument.collection_id).where(
            CollectionDocument.document_id.in_(document_ids),
        )
    )
    mapping: dict[str, list[str]] = {}
    for doc_id, col_id in result:
        mapping.setdefault(str(doc_id), []).append(str(col_id))
    return mapping


# ── Connector ACL ──────────────────────────────────────────────────────────────


async def batch_get_connector_acl_user_ids(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    connection_ids: list[UUID],
) -> dict[str, list[str]]:
    """Return {connection_id_str: [user_id, ...]} for a batch of connections."""
    if not connection_ids:
        return {}
    result = await db_session.execute(
        select(SourceAclMapping.connector_connection_id, SourceAclMapping.user_id).where(
            SourceAclMapping.organization_id == organization_id,
            SourceAclMapping.connector_connection_id.in_(connection_ids),
            SourceAclMapping.acl_effect == "allow",
            SourceAclMapping.is_active.is_(True),
            SourceAclMapping.principal_type == "user",
        )
    )
    mapping: dict[str, list[str]] = {}
    for conn_id, user_id in result:
        if conn_id and user_id:
            mapping.setdefault(str(conn_id), []).append(str(user_id))
    return mapping


async def batch_get_connection_ids_for_external_items(
    db_session: AsyncSession,
    *,
    external_item_ids: list[UUID],
) -> dict[str, str]:
    """Return {external_item_id_str: connection_id_str}."""
    if not external_item_ids:
        return {}
    result = await db_session.execute(
        select(ExternalItem.id, ExternalItem.connection_id).where(
            ExternalItem.id.in_(external_item_ids),
        )
    )
    return {str(item_id): str(conn_id) for item_id, conn_id in result if conn_id is not None}


# ── High-level context builders ───────────────────────────────────────────────


async def build_document_resource_context(
    db_session: AsyncSession,
    *,
    document,
    organization_id: UUID,
    subject_accessible_collection_ids: list[str],
) -> ResourceContext:
    """ResourceContext for a single Document (get, delete, upload)."""
    [context] = await build_document_resource_contexts_batch(
        db_session,
        documents=[document],
        organization_id=organization_id,
        subject_accessible_collection_ids=subject_accessible_collection_ids,
    )
    return context


async def build_document_resource_contexts_batch(
    db_session: AsyncSession,
    *,
    documents: list,
    organization_id: UUID,
    subject_accessible_collection_ids: list[str],
) -> list[ResourceContext]:
    """Build ResourceContext for a list of Documents using batched DB queries.

    The number of queries does not depend on the list length.
    """
    if not documents:
        return []

    doc_ids = [d.id for d in documents]

    # Batch: collection memberships
    collections_by_doc = await batch_get_collection_ids_for_documents(
        db_session, document_ids=doc_ids
    )

    # Batch: connector ACL for connector-backed documents
    ext_item_ids = [
        d.connector_external_item_id for d in documents if d.connector_external_item_id is not None
    ]
    ext_to_conn: dict[str, str] = {}
    conn_acl_by_conn: dict[str, list[str]] = {}
    if ext_item_ids:
        ext_to_conn = await batch_get_connection_ids_for_external_items(
            db_session, external_item_ids=ext_item_ids
        )
        unique_conn_ids = list({UUID(cid) for cid in ext_to_conn.values()})
        conn_acl_by_conn = await batch_get_connector_acl_user_ids(
            db_session,
            organization_id=organization_id,
            connection_ids=unique_conn_ids,
        )

    source_access = await source_access_by_document(
        db_session, organization_id=organization_id, documents=documents
    )
    connector_by_doc = {
        str(d.id): ext_to_conn[str(d.connector_external_item_id)]
        for d in documents
        if str(d.connector_external_item_id) in ext_to_conn
    }
    rules_by_doc = await load_document_rules(
        db_session,
        organization_id=organization_id,
        documents=documents,
        collection_ids=collections_by_doc,
        connector_ids=connector_by_doc,
    )

    contexts: list[ResourceContext] = []
    for doc in documents:
        doc_id_str = str(doc.id)
        connector_id = connector_by_doc.get(doc_id_str)
        contexts.append(
            ResourceContext(
                resource_type=ResourceType.document,
                resource_id=doc_id_str,
                organization_id=str(organization_id),
                owner_user_id=str(doc.uploaded_by_user_id) if doc.uploaded_by_user_id else None,
                collection_ids=collections_by_doc.get(doc_id_str, []),
                connector_id=connector_id,
                access_rules=rules_by_doc[doc_id_str],
                connector_allowed_user_ids=conn_acl_by_conn.get(connector_id or "", []),
                subject_accessible_collection_ids=subject_accessible_collection_ids,
                source_access=source_access.get(doc_id_str),
            )
        )
    return contexts


def build_collection_resource_context(
    *,
    collection,
    organization_id: UUID,
) -> ResourceContext:
    """Build a ResourceContext for a Collection.

    Its access policy, its member and role grants, and the saved access rules are applied by
    ``CollectionRepository`` in SQL. Rule 11 (role_permission) decides the rest.
    """
    return ResourceContext(
        resource_type=ResourceType.collection,
        resource_id=str(collection.id),
        organization_id=str(organization_id),
    )


async def build_connector_resource_contexts(
    db_session: AsyncSession,
    *,
    connections: Sequence[Any],
    organization_id: UUID,
) -> list[ResourceContext]:
    """ResourceContexts for ConnectorConnections, with their saved access rules."""
    rules = await load_rules(
        db_session,
        organization_id=organization_id,
        resource_ids={ResourceType.connector: {str(c.id) for c in connections}},
    )
    return [
        ResourceContext(
            resource_type=ResourceType.connector,
            resource_id=str(connection.id),
            organization_id=str(organization_id),
            access_rules=rules.of(ResourceType.connector, str(connection.id)),
        )
        for connection in connections
    ]
