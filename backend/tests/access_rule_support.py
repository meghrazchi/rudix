"""Shared setup for the access rule tests: an organization, members, documents and rules."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.agents.services.document_access import filter_authorized_documents
from app.models.authorization import ResourceAccessDeny, ResourceAccessGrant
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.document import Document
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User


async def add_org(db: AsyncSession) -> Organization:
    org = Organization(name="Rules", slug=f"rules-{uuid4().hex[:10]}")
    db.add(org)
    await db.flush()
    return org


async def add_member(db: AsyncSession, org: Organization, role: str = "member") -> User:
    user = User(
        organization_id=org.id,
        external_auth_id=f"rules-{uuid4().hex}",
        email=f"rules-{uuid4().hex[:8]}@example.com",
    )
    db.add(user)
    await db.flush()
    db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=role))
    await db.flush()
    return user


async def add_document(db: AsyncSession, org: Organization, **values: Any) -> Document:
    document = Document(
        **{
            "organization_id": org.id,
            "filename": "plan.pdf",
            "file_type": "pdf",
            "storage_bucket": "documents",
            "storage_object_key": uuid4().hex,
            "status": "indexed",
            **values,
        }
    )
    db.add(document)
    await db.flush()
    return document


async def add_synced_document(
    db: AsyncSession, org: Organization, *, policy: str
) -> tuple[ConnectorConnection, Document]:
    provider = ConnectorProvider(
        key=f"provider-{uuid4().hex[:8]}",
        display_name="Wiki",
        auth_type="oauth2",
        capabilities_json=[],
        config_schema_json={},
        rate_limits_json=[],
        export_formats_json=[],
        is_enabled=True,
    )
    db.add(provider)
    await db.flush()
    connection = ConnectorConnection(
        organization_id=org.id,
        provider_id=provider.id,
        display_name="Team wiki",
        status="active",
        auth_config_json={},
        source_access_policy=policy,
    )
    db.add(connection)
    await db.flush()
    item = ExternalItem(
        organization_id=org.id,
        connection_id=connection.id,
        provider_item_id=uuid4().hex,
        item_type="cloud_file",
        title="Page",
        source_url="https://example.com/page",
        content_hash="a" * 64,
        source_updated_at=datetime.now(tz=UTC),
        sync_version=1,
        visibility="restricted",
        metadata_json={},
        permissions_json={},
    )
    db.add(item)
    await db.flush()
    return connection, await add_document(db, org, connector_external_item_id=item.id)


async def add_collection(
    db: AsyncSession,
    org: Organization,
    *documents: Document,
    policy: str = "admin_only",
    archived: bool = False,
) -> Collection:
    collection = Collection(
        organization_id=org.id, name=uuid4().hex, access_policy=policy, is_archived=archived
    )
    db.add(collection)
    await db.flush()
    for document in documents:
        db.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    await db.flush()
    return collection


async def add_rule(
    db: AsyncSession,
    kind: str,
    org: Organization,
    *,
    who: User | str,
    what: Any = None,
    of: str = "document",
    action: str = "read_only",
    expires_at: datetime | None = None,
    status: str = "active",
    **values: Any,
) -> Any:
    """A stored row as earlier versions wrote it: the person only as ``principal_value``."""
    person = isinstance(who, User)
    model = ResourceAccessGrant if kind == "allow" else ResourceAccessDeny
    rule = model(
        **{
            "organization_id": org.id,
            "principal_type": "user" if person else "role",
            "principal_value": str(who.id) if isinstance(who, User) else who,
            "resource_type": of,
            "resource_id": None if what is None else str(getattr(what, "id", what)),
            "action": action,
            "status": status,
            "expires_at": expires_at,
            **values,
        }
    )
    db.add(rule)
    await db.flush()
    return rule


def principal(org: Organization, user: User, role: str = "member") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user.id), organization_id=str(org.id), roles=[role], auth_provider="app"
    )


def key_principal(org: Organization, user: User, *scopes: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user.id),
        organization_id=str(org.id),
        auth_provider="api_key",
        api_key_id=str(uuid4()),
        api_key_permissions=frozenset(scopes),
    )


async def allowed_actions_of(
    db: AsyncSession, org: Organization, who: AuthenticatedPrincipal, document: Document
) -> set[str]:
    """The actions that pass for one document."""
    return {
        action.value
        for action in Action
        if await filter_authorized_documents(
            db,
            principal=who,
            organization_id=UUID(str(org.id)),
            documents=[document],
            action=action,
        )
    }
