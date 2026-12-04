"""Provider credential storage (1.1.0, R11-02): repository, uniqueness, deferred secret."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import tenant_context
from app.domains.model_provider.repositories import credential_repository
from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.models.model_provider_settings import OrgModelProviderSettings
from app.models.organization import Organization
from app.models.provider_credential import OrgProviderCredential

pytestmark = pytest.mark.both_dialects

repo = ProviderCredentialRepository()
SECRET = "v1:ciphertext-not-a-real-key"


async def _org(db: AsyncSession) -> Organization:
    # Organization names are unique; PostgreSQL keeps rows committed by earlier tests.
    suffix = uuid4().hex[:8]
    org = Organization(name=f"Cred Org {suffix}", slug=f"cred-{suffix}")
    db.add(org)
    await db.flush()
    return org


async def _create(
    db: AsyncSession, org: Organization, provider: str = "openai", label: str = "main"
) -> OrgProviderCredential:
    return await repo.create(
        db,
        organization_id=org.id,
        provider=provider,
        label=label,
        encrypted_secret=SECRET,
        encryption_key_id="k1",
        encryption_algorithm="fernet",
        secret_fingerprint="f" * 64,
        secret_last4="abcd",
        base_url=None,
        actor_user_id=None,
    )


def _assert_live_index_violation(db: AsyncSession, error: IntegrityError) -> None:
    """The violation is the one-live-credential index, not another constraint."""
    message = str(error.orig)
    if db.get_bind().dialect.name == "postgresql":
        assert '"uq_org_provider_credentials_org_provider_live"' in message
    else:
        # SQLite names the columns of a violated unique index, not the index.
        expected = (
            "UNIQUE constraint failed: "
            "org_provider_credentials.organization_id, org_provider_credentials.provider"
        )
        assert expected in message


@pytest.mark.asyncio
async def test_create_and_get_active_returns_encrypted_row(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    created = await _create(db_session, org)
    found = await repo.get_active(db_session, organization_id=org.id, provider="openai")
    assert found is not None and found.id == created.id
    assert found.encrypted_secret == SECRET
    assert found.status == "active" and found.version == 1
    assert await repo.get_active(db_session, organization_id=org.id, provider="gemini") is None


@pytest.mark.asyncio
async def test_list_and_get_live_defer_the_secret(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    await _create(db_session, org, "openai")
    await _create(db_session, org, "anthropic")
    await db_session.commit()
    db_session.expunge_all()

    rows = await repo.list_for_org(db_session, organization_id=org.id)
    assert [row.provider for row in rows] == ["anthropic", "openai"]
    for row in rows:
        assert "encrypted_secret" in inspect(row).unloaded
        assert "encrypted_secret" not in vars(row)

    db_session.expunge_all()
    live = await repo.get_live(db_session, organization_id=org.id, provider="openai")
    assert live is not None and "encrypted_secret" in inspect(live).unloaded


@pytest.mark.asyncio
async def test_one_live_credential_per_org_and_provider(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    first = await _create(db_session, org)
    with pytest.raises(IntegrityError) as raised:
        async with db_session.begin_nested():
            await _create(db_session, org, label="second")
    _assert_live_index_violation(db_session, raised.value)
    # After revoking, a new credential for the same provider is allowed.
    await repo.revoke(db_session, first, actor_user_id=None)
    second = await _create(db_session, org, label="second")
    assert second.id != first.id
    assert await repo.get_live(db_session, organization_id=org.id, provider="openai") is not None
    # Another organization may hold its own key for the same provider.
    other = await _org(db_session)
    await _create(db_session, other)


@pytest.mark.asyncio
async def test_check_constraints_reject_unknown_provider_and_status(
    db_session: AsyncSession,
) -> None:
    org = await _org(db_session)
    with pytest.raises(IntegrityError):
        async with db_session.begin_nested():
            await _create(db_session, org, provider="unknown")
    row = await _create(db_session, org)
    row.status = "bogus"
    with pytest.raises(IntegrityError):
        await db_session.flush()


@pytest.mark.asyncio
async def test_rotate_bumps_version_and_resets_state(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _create(db_session, org)
    await repo.mark_invalid(db_session, row, error_code="auth_failed")
    assert row.status == "invalid" and row.last_error_code == "auth_failed"
    assert await repo.get_active(db_session, organization_id=org.id, provider="openai") is None
    live = await repo.get_live(db_session, organization_id=org.id, provider="openai")
    assert live is not None

    await repo.rotate(
        db_session,
        row,
        label="new",
        encrypted_secret="v1:other",
        encryption_key_id="k2",
        encryption_algorithm="fernet",
        secret_fingerprint="e" * 64,
        secret_last4="wxyz",
        base_url="https://api.openai.com",
        actor_user_id=None,
    )
    assert row.version == 2 and row.status == "active" and row.last_error_code is None
    assert row.label == "new" and row.secret_last4 == "wxyz" and row.encryption_key_id == "k2"
    await repo.mark_verified(db_session, row, now=datetime(2026, 1, 1, tzinfo=UTC))
    assert row.last_verified_at is not None and row.status == "active"


@pytest.mark.asyncio
async def test_touch_last_used_writes_at_most_once_per_hour(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _create(db_session, org)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert (
        await repo.touch_last_used(
            db_session, organization_id=org.id, credential_id=row.id, now=start
        )
        is True
    )
    soon = start + timedelta(minutes=59)
    assert (
        await repo.touch_last_used(
            db_session, organization_id=org.id, credential_id=row.id, now=soon
        )
        is False
    )
    later = start + timedelta(hours=1, minutes=1)
    assert (
        await repo.touch_last_used(
            db_session, organization_id=org.id, credential_id=row.id, now=later
        )
        is True
    )


@pytest.mark.asyncio
async def test_touch_last_used_ignores_other_organization(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _create(db_session, org)
    assert (
        await repo.touch_last_used(
            db_session, organization_id=uuid4(), credential_id=row.id, now=datetime.now(UTC)
        )
        is False
    )


@pytest.mark.asyncio
async def test_list_events_limit_is_clamped(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org(db_session)
    row = await _create(db_session, org)
    for _ in range(3):
        await repo.add_event(db_session, row=row, event_type="set", actor_user_id=None)
    monkeypatch.setattr(credential_repository, "MAX_EVENTS_LIMIT", 2)
    assert len(await repo.list_events(db_session, organization_id=org.id, limit=999)) == 2
    assert len(await repo.list_events(db_session, organization_id=org.id, limit=0)) == 1


@pytest.mark.asyncio
async def test_events_are_append_only_history_without_secret(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    row = await _create(db_session, org)
    await repo.add_event(db_session, row=row, event_type="set", actor_user_id=None)
    await repo.add_event(
        db_session,
        row=row,
        event_type="verification_failed",
        actor_user_id=None,
        error_code="auth_failed",
    )
    events = await repo.list_events(db_session, organization_id=org.id)
    assert {event.event_type for event in events} == {"set", "verification_failed"}
    assert all(event.secret_fingerprint == "f" * 64 for event in events)
    assert not any(SECRET in repr(vars(event)) for event in events)
    only = await repo.list_events(db_session, organization_id=org.id, provider="gemini")
    assert list(only) == []
    filtered = await repo.list_events(db_session, organization_id=org.id, provider="openai")
    assert len(filtered) == 2


@pytest.mark.asyncio
async def test_tenant_guard_hides_other_organizations_rows(db_session: AsyncSession) -> None:
    org_a = await _org(db_session)
    org_b = await _org(db_session)
    await _create(db_session, org_a)
    await _create(db_session, org_b, "anthropic")
    await db_session.commit()
    with tenant_context.tenant_scoped_session(db_session, org_a.id):
        # Even asking for org B's id returns nothing under org A's bound tenant.
        assert (
            await repo.get_active(db_session, organization_id=org_b.id, provider="anthropic")
            is None
        )
        rows = await repo.list_for_org(db_session, organization_id=org_a.id)
        assert [row.provider for row in rows] == ["openai"]


@pytest.mark.asyncio
async def test_settings_own_keys_only_defaults_to_false(db_session: AsyncSession) -> None:
    org = await _org(db_session)
    settings_row = OrgModelProviderSettings(organization_id=org.id)
    db_session.add(settings_row)
    await db_session.flush()
    await db_session.refresh(settings_row)
    assert settings_row.own_keys_only is False
