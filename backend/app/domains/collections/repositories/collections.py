from __future__ import annotations

from builtins import list as list_
from collections.abc import Collection as Collection_
from collections.abc import Sequence
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import and_, case, delete, exists, false, func, or_, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.application.graph.relation_events import request_relation_sync
from app.auth.access_rules import collection_rules_for
from app.domains.documents.repositories.documents import ACCESS_COLUMNS, DocumentAccessRow
from app.models.collection import Collection, CollectionAccessGrant, CollectionDocument
from app.models.document import Document
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.user import User

_ADMIN_ROLES: frozenset[str] = frozenset(
    {OrganizationRole.owner.value, OrganizationRole.admin.value}
)


class CollectionRepository:
    # ── Access filter ──────────────────────────────────────────────────────────

    @staticmethod
    def _policy_filter(user_id: UUID, user_roles: list_[str]) -> Any | None:
        """
        Returns a SQLAlchemy WHERE condition for non-admin users, or None for admins.
        Admins (owner/admin org role) and collection owners always bypass restrictions.
        """
        if _ADMIN_ROLES.intersection(user_roles):
            return None

        non_empty_roles = [r for r in user_roles if r]

        role_grant = exists(
            select(CollectionAccessGrant.id).where(
                CollectionAccessGrant.collection_id == Collection.id,
                CollectionAccessGrant.grantee_type == "role",
                CollectionAccessGrant.grantee_value.in_(non_empty_roles)
                if non_empty_roles
                else CollectionAccessGrant.grantee_value == "__never__",
            )
        )
        member_grant = exists(
            select(CollectionAccessGrant.id).where(
                CollectionAccessGrant.collection_id == Collection.id,
                CollectionAccessGrant.grantee_type == "member",
                CollectionAccessGrant.grantee_value == str(user_id),
            )
        )

        return or_(
            Collection.owner_id == user_id,
            Collection.access_policy == "org_wide",
            and_(Collection.access_policy == "selected_roles", role_grant),
            and_(Collection.access_policy == "selected_members", member_grant),
            # 'admin_only' is excluded — non-admins cannot access those collections
        )

    async def _access_filter(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        user_roles: list_[str],
        with_allow_rules: bool = False,
    ) -> Any | None:
        """The access policy, minus collections a rule blocks for this person.

        ``with_allow_rules`` adds collections that a rule opens for reading. Only callers that
        show a collection ask for it: such a rule must not let anybody change the collection
        or reach all documents in it for every action.
        """
        policy = self._policy_filter(user_id, user_roles)
        if policy is None:
            return None
        rules = await collection_rules_for(
            session, organization_id=organization_id, user_id=user_id, roles=user_roles
        )
        if rules.deny_all:
            return false()
        if with_allow_rules:
            if rules.allow_all:
                policy = true()
            elif rules.allowed:
                policy = or_(policy, Collection.id.in_(rules.allowed))
        if rules.denied:
            policy = and_(policy, Collection.id.not_in(rules.denied))
        return policy

    # ── CRUD ───────────────────────────────────────────────────────────────────

    async def create(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        owner_id: UUID,
        name: str,
        description: str | None,
        access_policy: str,
        is_dynamic: bool = False,
        rule_schema: dict | None = None,
    ) -> Collection:
        collection = Collection(
            organization_id=organization_id,
            owner_id=owner_id,
            name=name.strip(),
            description=description,
            access_policy=access_policy,
            is_dynamic=is_dynamic,
            rule_schema=rule_schema,
        )
        session.add(collection)
        await session.flush()
        await session.refresh(collection, ["owner"])
        return collection

    async def get(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        user_roles: list[str],
        with_allow_rules: bool = False,
    ) -> Collection | None:
        stmt = (
            select(Collection)
            .options(selectinload(Collection.owner))
            .where(
                Collection.id == collection_id,
                Collection.organization_id == organization_id,
                Collection.is_archived.is_(False),
            )
        )
        access = await self._access_filter(
            session,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=user_roles,
            with_allow_rules=with_allow_rules,
        )
        if access is not None:
            stmt = stmt.where(access)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def list(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        user_roles: list[str],
        name_query: str | None = None,
        review_status: str | None = None,
        limit: int = 20,
        offset: int = 0,
        with_allow_rules: bool = False,
    ) -> list_[Collection]:
        stmt = (
            select(Collection)
            .options(selectinload(Collection.owner))
            .where(
                Collection.organization_id == organization_id,
                Collection.is_archived.is_(False),
            )
        )
        access = await self._access_filter(
            session,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=user_roles,
            with_allow_rules=with_allow_rules,
        )
        if access is not None:
            stmt = stmt.where(access)
        if name_query:
            stmt = stmt.where(Collection.name.ilike(f"%{name_query.strip()}%"))
        if review_status is not None:
            stmt = stmt.where(Collection.review_status == review_status)
        stmt = stmt.order_by(Collection.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def count(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        user_roles: list[str],
        name_query: str | None = None,
        review_status: str | None = None,
        with_allow_rules: bool = False,
    ) -> int:
        stmt = select(func.count(Collection.id)).where(
            Collection.organization_id == organization_id,
            Collection.is_archived.is_(False),
        )
        access = await self._access_filter(
            session,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=user_roles,
            with_allow_rules=with_allow_rules,
        )
        if access is not None:
            stmt = stmt.where(access)
        if name_query:
            stmt = stmt.where(Collection.name.ilike(f"%{name_query.strip()}%"))
        if review_status is not None:
            stmt = stmt.where(Collection.review_status == review_status)
        result = await session.execute(stmt)
        return result.scalar_one()

    async def count_documents_by_collection_ids(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        collection_ids: list_[UUID],
    ) -> dict[UUID, tuple[int, int]]:
        """Return ``{collection_id: (document_count, indexed_count)}`` in one grouped query.

        Deleted documents keep their membership row but do not count. Collections outside ``organization_id`` and
        collections with no documents are absent; callers default to ``(0, 0)``.
        """
        if not collection_ids:
            return {}
        indexed = func.coalesce(
            func.sum(case((Document.status == DocumentStatus.indexed.value, 1), else_=0)),
            0,
        )
        result = await session.execute(
            select(
                CollectionDocument.collection_id,
                func.count(CollectionDocument.document_id),
                indexed,
            )
            .join(Collection, Collection.id == CollectionDocument.collection_id)
            .join(Document, Document.id == CollectionDocument.document_id)
            .where(
                CollectionDocument.collection_id.in_(collection_ids),
                Collection.organization_id == organization_id,
                Document.status != DocumentStatus.deleted.value,
            )
            .group_by(CollectionDocument.collection_id)
        )
        return {row[0]: (int(row[1]), int(row[2])) for row in result.all()}

    async def list_member_access_rows(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        collection_ids: Sequence[UUID],
        limit: int | None = None,
        review_status: str | None = None,
    ) -> list_[tuple[UUID, DocumentAccessRow]]:
        """``(collection_id, document)`` of each membership, without deleted documents."""
        if not collection_ids:
            return []
        statement = (
            select(CollectionDocument.collection_id, *ACCESS_COLUMNS)
            .join(Collection, Collection.id == CollectionDocument.collection_id)
            .join(Document, Document.id == CollectionDocument.document_id)
            .where(
                CollectionDocument.collection_id.in_(collection_ids),
                Collection.organization_id == organization_id,
                Document.status != DocumentStatus.deleted.value,
            )
            .limit(limit)
        )
        if review_status is not None:
            statement = statement.where(Document.review_status == review_status)
        rows = (await session.execute(statement)).all()
        return [(row[0], DocumentAccessRow(*row[1:])) for row in rows]

    async def update(
        self,
        session: AsyncSession,
        *,
        collection: Collection,
        name: str | None = None,
        description: str | None = None,
        access_policy: str | None = None,
        review_status: str | None = None,
        review_owner_id: UUID | None = None,
        review_due_date: date | None = None,
        expiry_date: date | None = None,
        trust_level: str | None = None,
        rule_schema: dict | None = None,
        clear_rule_schema: bool = False,
    ) -> Collection:
        if name is not None:
            collection.name = name.strip()
        if description is not None:
            collection.description = description or None
        if access_policy is not None:
            collection.access_policy = access_policy
        if review_status is not None:
            collection.review_status = review_status
        if review_owner_id is not None:
            collection.review_owner_id = review_owner_id
        if review_due_date is not None:
            collection.review_due_date = review_due_date
        if expiry_date is not None:
            collection.expiry_date = expiry_date
        if trust_level is not None:
            collection.trust_level = trust_level
        if rule_schema is not None:
            collection.rule_schema = rule_schema
        elif clear_rule_schema:
            collection.rule_schema = None
        await session.flush()
        # ``updated_at`` is set by the database (``onupdate``) and expired by the flush;
        # load it here so the response does not lazy-load it outside the async context.
        await session.refresh(collection, ["owner", "updated_at"])
        return collection

    async def set_rules(
        self,
        session: AsyncSession,
        *,
        collection: Collection,
        rule_schema: dict,
    ) -> Collection:
        collection.rule_schema = rule_schema
        collection.is_dynamic = True
        await session.flush()
        return collection

    async def list_dynamic_active(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
    ) -> list_[Collection]:
        result = await session.execute(
            select(Collection).where(
                Collection.organization_id == organization_id,
                Collection.is_dynamic.is_(True),
                Collection.is_archived.is_(False),
                Collection.rule_schema.is_not(None),
            )
        )
        return list(result.scalars().all())

    async def archive(self, session: AsyncSession, *, collection: Collection) -> Collection:
        collection.is_archived = True
        await session.flush()
        return collection

    async def list_documents(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
        review_status: str | None = None,
        only_ids: Collection_[UUID] | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list_[Document], int]:
        """A page of the collection's documents and their total, without deleted ones."""
        conditions = [
            CollectionDocument.collection_id == collection_id,
            Document.status != DocumentStatus.deleted.value,
        ]
        if review_status is not None:
            conditions.append(Document.review_status == review_status)
        if only_ids is not None:
            conditions.append(Document.id.in_(list(only_ids)))
        membership = CollectionDocument.document_id == Document.id
        result = await session.execute(
            select(Document)
            .join(CollectionDocument, membership)
            .where(*conditions)
            .order_by(Document.created_at.desc(), Document.id.desc())
            .limit(limit)
            .offset(offset)
        )
        total = await session.scalar(
            select(func.count(Document.id)).join(CollectionDocument, membership).where(*conditions)
        )
        return list(result.scalars().all()), int(total or 0)

    async def document_in_collection(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
        document_id: UUID,
    ) -> bool:
        result = await session.execute(
            select(CollectionDocument).where(
                CollectionDocument.collection_id == collection_id,
                CollectionDocument.document_id == document_id,
            )
        )
        return result.scalar_one_or_none() is not None

    async def add_document(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
        document_id: UUID,
    ) -> None:
        membership = CollectionDocument(
            collection_id=collection_id,
            document_id=document_id,
        )
        session.add(membership)
        await session.flush()
        await request_relation_sync(session, [document_id], reason="collection")

    async def remove_document(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
        document_id: UUID,
    ) -> bool:
        result = await session.execute(
            delete(CollectionDocument).where(
                CollectionDocument.collection_id == collection_id,
                CollectionDocument.document_id == document_id,
            )
        )
        removed = int(getattr(result, "rowcount", 0) or 0) > 0
        if removed:
            await request_relation_sync(session, [document_id], reason="collection")
        return removed

    async def set_document_collections(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        organization_id: UUID,
        collection_ids: list_[UUID],
    ) -> list_[Collection]:
        await session.execute(
            delete(CollectionDocument).where(
                CollectionDocument.document_id == document_id,
                CollectionDocument.collection_id.in_(
                    select(Collection.id).where(Collection.organization_id == organization_id)
                ),
            )
        )
        for cid in collection_ids:
            session.add(CollectionDocument(collection_id=cid, document_id=document_id))
        await session.flush()
        await request_relation_sync(session, [document_id], reason="collection")

        if not collection_ids:
            return []
        result = await session.execute(
            select(Collection)
            .options(selectinload(Collection.owner))
            .where(
                Collection.id.in_(collection_ids),
                Collection.organization_id == organization_id,
            )
        )
        return list(result.scalars().all())

    async def get_document_collections(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        organization_id: UUID,
        user_id: UUID,
        user_roles: list_[str],
    ) -> list_[Collection]:
        stmt = (
            select(Collection)
            .options(selectinload(Collection.owner))
            .join(CollectionDocument, CollectionDocument.collection_id == Collection.id)
            .where(
                CollectionDocument.document_id == document_id,
                Collection.organization_id == organization_id,
                Collection.is_archived.is_(False),
            )
        )
        access = await self._access_filter(
            session,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=user_roles,
        )
        if access is not None:
            stmt = stmt.where(access)
        result = await session.execute(stmt)
        return list(result.scalars().all())

    async def get_owner(self, session: AsyncSession, *, user_id: UUID) -> User | None:
        result = await session.execute(select(User).where(User.id == user_id))
        return result.scalar_one_or_none()

    # ── Access policy management ───────────────────────────────────────────────

    async def get_policy(
        self,
        session: AsyncSession,
        *,
        collection_id: UUID,
    ) -> list_[CollectionAccessGrant]:
        result = await session.execute(
            select(CollectionAccessGrant)
            .where(CollectionAccessGrant.collection_id == collection_id)
            .order_by(CollectionAccessGrant.grantee_type, CollectionAccessGrant.grantee_value)
        )
        return list(result.scalars().all())

    async def set_policy(
        self,
        session: AsyncSession,
        *,
        collection: Collection,
        access_policy: str,
        grants: list_[
            dict
        ],  # list of {"grantee_type": ..., "grantee_value": ..., "granted_by_id": ...}
    ) -> list_[CollectionAccessGrant]:
        # Update the policy mode on the collection
        collection.access_policy = access_policy

        # Replace all existing grants for this collection
        await session.execute(
            delete(CollectionAccessGrant).where(
                CollectionAccessGrant.collection_id == collection.id
            )
        )

        new_grants: list[CollectionAccessGrant] = []
        for grant in grants:
            g = CollectionAccessGrant(
                collection_id=collection.id,
                grantee_type=grant["grantee_type"],
                grantee_value=grant["grantee_value"],
                granted_by_id=grant.get("granted_by_id"),
            )
            session.add(g)
            new_grants.append(g)

        await session.flush()
        return new_grants
