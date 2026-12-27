"""What a link opens: the readers of that one connection, for that one member, while it lasts."""

# ruff: noqa: I001
from tests.cov_http3_support import seed_user

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy import delete, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.permission_fingerprint import compute_permission_fingerprint
from app.auth import source_access
from app.auth.source_access import count_readable_documents, readable_item_ids
from app.domains.connectors.repositories.account_links import AccountLinkRepository
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import ExternalItemAccess, ExternalItemReader, ExternalPrincipal
from app.models.connector_account_link import ConnectorAccountLink
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.connector_sync_support import Tenant, seed_tenant
from tests.test_source_access_c0a import _enforced, _member, _offline, _visible  # noqa: F401

pytest_plugins = ["tests.cov_http3_support"]
both = pytest.mark.both_dialects

# As from a source that gives no addresses.
ANN = AccessPrincipal.user("1001")
BOB = AccessPrincipal.user("1002")
TEAM = AccessPrincipal.group("g-team")
ACCESS = {
    0: ItemAccess.restricted([ANN]),
    1: ItemAccess.restricted([TEAM]),
    2: ItemAccess.restricted([BOB]),
    3: ItemAccess.unknown(),
}


def _link(tenant: Tenant, user_id: str | UUID, account: str) -> ConnectorAccountLink:
    return ConnectorAccountLink(
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        user_id=UUID(str(user_id)),
        provider_user_id=account,
        linked_at=datetime.now(UTC),
    )


async def _second_connection(session: AsyncSession, tenant: Tenant) -> UUID:
    """Another source of the organization that uses the same ids for other people."""
    first = await session.get_one(ConnectorConnection, tenant.connection_id)
    second = ConnectorConnection(
        organization_id=tenant.org_id,
        provider_id=first.provider_id,
        display_name="Second",
        status="active",
        source_access_policy="enforced",
    )
    session.add(second)
    await session.flush()
    ids = {"organization_id": tenant.org_id, "connection_id": second.id}
    item = ExternalItem(
        **ids,
        provider_item_id="other",
        item_type="record",
        title="Other",
        source_url="https://source.example.test/other",
        content_hash="0" * 64,
        source_updated_at=datetime.now(UTC),
    )
    person = ExternalPrincipal(**ids, kind="user", provider_id="1001")
    session.add_all([item, person])
    await session.flush()
    session.add_all(
        [
            ExternalItemAccess(
                **ids, external_item_id=item.id, mode="restricted", access_hash="0" * 64
            ),
            ExternalItemReader(
                organization_id=tenant.org_id, external_item_id=item.id, principal_id=person.id
            ),
        ]
    )
    await session.flush()
    return item.id


@both
async def test_a_link_opens_what_the_account_may_read(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 4, access=ACCESS, groups={"g-team": [ANN]})
    ann = await _member(db_session, tenant, "ann@example.test")
    eve = await _member(db_session, tenant, "eve@example.test")
    other_item = await _second_connection(db_session, tenant)
    assert await _visible(db_session, tenant, ann) == set()

    await db_session.execute(update(Document).values(status=DocumentStatus.indexed.value))

    async def fingerprint() -> str:
        return str(
            await compute_permission_fingerprint(
                db_session,
                principal=ann,
                organization_id=tenant.org_id,
                user_id=UUID(ann.user_id),
                user_roles=["member"],
                document_ids=None,
                max_documents=100,
            )
        )

    before = await fingerprint()
    db_session.add(_link(tenant, ann.user_id, "1001"))
    await db_session.flush()
    assert await _visible(db_session, tenant, ann) == {0, 1}, "directly and through a group"
    assert await _visible(db_session, tenant, eve) == set()
    assert await fingerprint() != before, "no cached answer of before is reused"
    who = {"organization_id": tenant.org_id, "user_id": UUID(ann.user_id)}
    # The same id in another connection is somebody else.
    assert await readable_item_ids(db_session, **who, item_ids=[other_item]) == set()
    count = await count_readable_documents(
        db_session, **who, email="ann@example.test", connection_id=tenant.connection_id
    )
    assert count == 2

    assert await AccountLinkRepository().remove(
        db_session, connection_id=tenant.connection_id, **who
    )
    assert await _visible(db_session, tenant, ann) == set()
    assert await fingerprint() == before


@both
async def test_leaving_or_being_deactivated_ends_the_access(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 4, access=ACCESS)
    for number, email in enumerate(("ann@example.test", "bob@example.test")):
        person = await _member(db_session, tenant, email)
        db_session.add(_link(tenant, person.user_id, f"100{number + 1}"))
        await db_session.flush()
        user_id = UUID(person.user_id)
        who = {"organization_id": tenant.org_id, "user_id": user_id}
        items = (await db_session.scalars(sa.select(ExternalItem.id))).all()
        assert len(await readable_item_ids(db_session, **who, item_ids=items)) == 1
        if number == 0:
            await db_session.execute(
                delete(OrganizationMember).where(OrganizationMember.user_id == user_id)
            )
        else:
            await db_session.execute(update(User).where(User.id == user_id).values(is_active=False))
        assert await readable_item_ids(db_session, **who, item_ids=items) == set()
        count = await AccountLinkRepository().count(
            db_session, organization_id=tenant.org_id, connection_id=tenant.connection_id
        )
        # Somebody who left is not counted; a deactivated member can come back.
        assert count == number


@both
async def test_a_link_with_an_address_match_adds_up(db_session: AsyncSession) -> None:
    """Two accounts of one person, one known by address and one by link."""
    tenant, _ = await _enforced(
        db_session,
        2,
        access={
            0: ItemAccess.restricted([AccessPrincipal.user("1001", "ann@example.test")]),
            1: ItemAccess.restricted([BOB]),
        },
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == {0}
    db_session.add(_link(tenant, ann.user_id, "1002"))
    await db_session.flush()
    assert await _visible(db_session, tenant, ann) == {0, 1}


@pytest.mark.requires_postgres
async def test_postgres_cascades_and_unique_accounts(pg_session: AsyncSession) -> None:
    tenant = await seed_tenant(pg_session)
    org = await pg_session.get_one(Organization, tenant.org_id)
    ann, _ = await seed_user(pg_session, org)
    bob, _ = await seed_user(pg_session, org)
    links = AccountLinkRepository()
    where = {"organization_id": tenant.org_id, "connection_id": tenant.connection_id}
    assert await links.add(pg_session, _link(tenant, ann.id, "1001"))
    assert not await links.add(pg_session, _link(tenant, bob.id, "1001"))
    assert not await links.add(pg_session, _link(tenant, ann.id, "1002"))
    assert await links.add(pg_session, _link(tenant, bob.id, "1002"))
    # Only members can have a link, and leaving removes it.
    elsewhere = await seed_tenant(pg_session)
    outsider, _ = await seed_user(
        pg_session, await pg_session.get_one(Organization, elsewhere.org_id)
    )
    with pytest.raises(IntegrityError):
        async with pg_session.begin_nested():
            pg_session.add(_link(tenant, outsider.id, "1003"))
    await pg_session.execute(delete(OrganizationMember).where(OrganizationMember.user_id == ann.id))
    assert await links.get(pg_session, **where, user_id=ann.id) is None
    assert await links.get(pg_session, **where, user_id=bob.id) is not None
    await pg_session.execute(
        delete(ConnectorConnection).where(ConnectorConnection.id == tenant.connection_id)
    )
    left = await pg_session.scalar(
        sa.select(sa.func.count(ConnectorAccountLink.id)).where(
            ConnectorAccountLink.organization_id == tenant.org_id
        )
    )
    assert left == 0


def test_the_check_is_one_statement_without_or() -> None:
    """Each way to find a person has its own index; an OR over both would use neither."""
    statement = sa.select(
        source_access._principals_of(uuid4(), uuid4(), "a@example.test").subquery()
    )
    sql = str(statement.compile(dialect=postgresql.dialect()))
    assert " OR " not in sql and "connector_account_links" in sql
