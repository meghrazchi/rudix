"""Update paths of the RAG profile and feature flag repositories, and payload sanitising."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.repositories.feature_flags import FeatureFlagRepository
from app.domains.pipeline.services.pipeline_event_service import sanitize_pipeline_payload
from app.domains.rag_profiles.repositories.rag_profiles import RagProfileRepository
from app.models import Organization


@pytest_asyncio.fixture
async def org_id(db_session: AsyncSession) -> UUID:
    organization = Organization(name="small-cov", slug="small-cov")
    db_session.add(organization)
    await db_session.flush()
    return organization.id


async def test_rag_profile_update_applies_only_given_fields(
    db_session: AsyncSession, org_id: UUID
) -> None:
    repo = RagProfileRepository()
    profile = await repo.create_profile(
        db_session,
        organization_id=org_id,
        name="Base",
        description="old",
        config={"k": 1},
        is_default=False,
        created_by_id=None,
    )

    renamed = await repo.update_profile(db_session, profile, name="Renamed", description="new")
    assert (renamed.name, renamed.description, renamed.config) == ("Renamed", "new", {"k": 1})

    untouched = await repo.update_profile(db_session, profile)
    assert (untouched.name, untouched.description) == ("Renamed", "new")

    full = await repo.update_profile(
        db_session, profile, config={"k": 2}, is_default=True, is_archived=True
    )
    assert (full.config, full.is_default, full.is_archived) == ({"k": 2}, True, True)


async def test_collection_override_upsert_replaces_the_profile(
    db_session: AsyncSession, org_id: UUID
) -> None:
    repo = RagProfileRepository()
    collection_id, first, second = uuid4(), uuid4(), uuid4()

    created = await repo.upsert_collection_override(
        db_session,
        organization_id=org_id,
        collection_id=collection_id,
        rag_profile_id=first,
        created_by_id=None,
    )
    replaced = await repo.upsert_collection_override(
        db_session,
        organization_id=org_id,
        collection_id=collection_id,
        rag_profile_id=second,
        created_by_id=None,
    )
    assert replaced.id == created.id
    assert replaced.rag_profile_id == second
    # A different organisation does not see the override.
    assert (
        await repo.get_collection_override(
            db_session, organization_id=uuid4(), collection_id=collection_id
        )
        is None
    )


async def test_feature_flag_upsert_updates_an_existing_override(
    db_session: AsyncSession, org_id: UUID
) -> None:
    repo = FeatureFlagRepository()
    user_a, user_b = uuid4(), uuid4()

    first = await repo.upsert(
        db_session,
        organization_id=org_id,
        flag_name="enable_x",
        enabled=True,
        reason="pilot",
        overridden_by_user_id=user_a,
    )
    second = await repo.upsert(
        db_session,
        organization_id=org_id,
        flag_name="enable_x",
        enabled=False,
        reason=None,
        overridden_by_user_id=user_b,
    )
    assert second.id == first.id
    assert (second.enabled, second.reason, second.overridden_by_user_id) == (False, None, user_b)
    fetched = await repo.get(db_session, organization_id=org_id, flag_name="enable_x")
    assert fetched is not None and fetched.enabled is False


def test_sanitize_payload_normalises_scalar_types() -> None:
    moment = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    unique = uuid4()

    class _Custom:
        def __str__(self) -> str:
            return "custom-" + "x" * 500

    sanitized = sanitize_pipeline_payload(
        {
            "cost": Decimal("1.25"),
            "when": moment,
            "id": unique,
            "flag": True,
            "none": None,
            "obj": _Custom(),
        }
    )
    assert isinstance(sanitized, dict)
    assert sanitized["cost"] == 1.25 and isinstance(sanitized["cost"], float)
    assert sanitized["when"] == moment.isoformat()
    assert sanitized["id"] == str(unique)
    assert sanitized["flag"] is True and sanitized["none"] is None
    custom = sanitized["obj"]
    assert isinstance(custom, str) and custom.startswith("custom-x") and "[truncated]" in custom
