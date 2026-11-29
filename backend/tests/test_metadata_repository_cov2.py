"""Coverage round 2: taxonomy metadata repositories against the real (SQLite) schema."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.metadata.repositories.metadata import (
    DocumentMetadataRepository,
    MetadataFieldRepository,
)
from app.models.organization import Organization

pytestmark = pytest.mark.asyncio

_fields = MetadataFieldRepository()
_values = DocumentMetadataRepository()


async def _org(db: AsyncSession, name: str) -> Organization:
    org = Organization(name=name, slug=f"{name}-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    return org


async def _field(db: AsyncSession, org: Organization, name: str, *, field_type: str = "text"):  # type: ignore[no-untyped-def]
    return await _fields.create(
        db,
        organization_id=org.id,
        name=name,
        display_name=name.title(),
        field_type=field_type,
        allowed_values=["a", "b"] if field_type == "select" else None,
        is_required=False,
        is_filterable=True,
        description=None,
        sort_order=0,
    )


async def test_update_applies_only_given_fields(db_session: AsyncSession) -> None:
    org = await _org(db_session, "meta-update")
    field = await _field(db_session, org, "tier", field_type="select")

    await _fields.update(
        db_session,
        field,
        display_name="Tier!",
        allowed_values=["a", "b", "c"],
        is_required=True,
        is_filterable=False,
        description="d",
        sort_order=4,
        is_active=False,
    )
    assert (field.display_name, field.allowed_values) == ("Tier!", ["a", "b", "c"])
    assert (field.is_required, field.is_filterable, field.is_active) == (True, False, False)
    assert (field.description, field.sort_order) == ("d", 4)

    await _fields.update(
        db_session,
        field,
        display_name=None,
        allowed_values=None,
        is_required=None,
        is_filterable=None,
        description=None,
        sort_order=None,
        is_active=None,
    )
    assert field.display_name == "Tier!" and field.sort_order == 4

    # inactive fields are hidden unless asked for, and counted the same way
    assert await _fields.list_all(db_session, organization_id=org.id) == []
    assert await _fields.count(db_session, organization_id=org.id) == 0
    assert (
        len(await _fields.list_all(db_session, organization_id=org.id, include_inactive=True)) == 1
    )
    assert await _fields.count(db_session, organization_id=org.id, include_inactive=True) == 1
    assert await _fields.get_by_name(db_session, name="tier", organization_id=org.id) is field
    other = await _org(db_session, "meta-other")
    assert await _fields.get(db_session, field_id=field.id, organization_id=other.id) is None


async def test_upsert_and_delete_value(db_session: AsyncSession) -> None:
    org = await _org(db_session, "meta-values")
    field = await _field(db_session, org, "region")
    doc_id = uuid4()

    first = await _values.upsert_value(
        db_session,
        document_id=doc_id,
        field_id=field.id,
        organization_id=org.id,
        value_text="eu",
        value_json=None,
    )
    again = await _values.upsert_value(
        db_session,
        document_id=doc_id,
        field_id=field.id,
        organization_id=org.id,
        value_text="us",
        value_json=["us"],
    )
    assert again is first and first.value_text == "us" and first.value_json == ["us"]
    stored = await _values.get_document_metadata(
        db_session, document_id=doc_id, organization_id=org.id
    )
    assert [row.value_text for row in stored] == ["us"]
    assert (
        await _values.get_document_metadata(db_session, document_id=doc_id, organization_id=uuid4())
        == []
    )

    assert await _values.delete_value(db_session, document_id=doc_id, field_id=field.id) is True
    assert await _values.delete_value(db_session, document_id=doc_id, field_id=field.id) is False
    assert await _values.get_value(db_session, document_id=doc_id, field_id=field.id) is None


async def test_list_documents_by_metadata_intersects_filters(db_session: AsyncSession) -> None:
    org = await _org(db_session, "meta-filter")
    region = await _field(db_session, org, "region")
    tier = await _field(db_session, org, "tier")
    d1, d2, d3 = uuid4(), uuid4(), uuid4()
    for doc, field, value in (
        (d1, region, "eu"),
        (d1, tier, "gold"),
        (d2, region, "eu"),
        (d2, tier, "silver"),
        (d3, region, "us"),
    ):
        await _values.upsert_value(
            db_session,
            document_id=doc,
            field_id=field.id,
            organization_id=org.id,
            value_text=value,
            value_json=None,
        )

    async def run(filters: list[dict]) -> set:  # type: ignore[type-arg]
        return set(
            await _values.list_documents_by_metadata(
                db_session, organization_id=org.id, filters=filters
            )
        )

    assert await run([]) == set()
    assert await run([{"field_id": region.id, "value": "eu"}]) == {d1, d2}
    assert await run([{"field_id": region.id, "value": ["eu", "us"]}]) == {d1, d2, d3}
    both = [{"field_id": str(region.id), "value": "eu"}, {"field_id": tier.id, "value": "gold"}]
    assert await run(both) == {d1}
    other_org = await _org(db_session, "meta-filter-other")
    assert (
        await _values.list_documents_by_metadata(
            db_session,
            organization_id=other_org.id,
            filters=[{"field_id": region.id, "value": "eu"}],
        )
        == []
    )


async def test_audit_log_roundtrip_is_org_scoped(db_session: AsyncSession) -> None:
    org = await _org(db_session, "meta-audit")
    field = await _field(db_session, org, "region")
    doc_id = uuid4()
    for action in ("set", "delete"):
        await _values.write_audit(
            db_session,
            document_id=doc_id,
            field_id=field.id,
            organization_id=org.id,
            changed_by_id=None,
            old_value=None,
            new_value="eu",
            action=action,
        )
    rows = await _values.list_audit(db_session, document_id=doc_id, organization_id=org.id)
    assert {r.action for r in rows} == {"set", "delete"}
    assert await _values.count_audit(db_session, document_id=doc_id, organization_id=org.id) == 2
    assert await _values.list_audit(db_session, document_id=doc_id, organization_id=uuid4()) == []
