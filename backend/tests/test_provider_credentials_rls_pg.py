"""RLS on organization provider credentials (1.1.0, R11-02): another organization's session
sees no rows and cannot write them."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.models.organization import Organization
from tests.conftest import RlsProbe

pytestmark = pytest.mark.requires_postgres


@pytest.mark.asyncio
async def test_other_organization_sees_no_credentials(rls_probe_session: RlsProbe) -> None:
    session = rls_probe_session.session
    org_a = Organization(name="A", slug=f"rls-a-{uuid4().hex[:8]}")
    org_b = Organization(name="B", slug=f"rls-b-{uuid4().hex[:8]}")
    session.add_all([org_a, org_b])
    await session.flush()
    repo = ProviderCredentialRepository()
    row = await repo.create(
        session,
        organization_id=org_a.id,
        provider="openai",
        label="main",
        encrypted_secret="v1:x",
        encryption_key_id="k1",
        encryption_algorithm="fernet",
        secret_fingerprint="f" * 64,
        secret_last4="abcd",
        base_url=None,
        actor_user_id=None,
    )
    await repo.add_event(session, row=row, event_type="set", actor_user_id=None)

    await rls_probe_session.become_probe(organization_id=org_b.id, mode="strict")
    for table in ("org_provider_credentials", "org_provider_credential_events"):
        count = (await session.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
        assert count == 0, table
    await rls_probe_session.become_probe(organization_id=org_a.id, mode="strict")
    count = (
        await session.execute(text("SELECT count(*) FROM org_provider_credentials"))
    ).scalar_one()
    assert count == 1


@pytest.mark.asyncio
async def test_strict_mode_without_tenant_sees_nothing_and_cannot_write(
    rls_probe_session: RlsProbe,
) -> None:
    session = rls_probe_session.session
    org = Organization(name="C", slug=f"rls-c-{uuid4().hex[:8]}")
    session.add(org)
    await session.flush()
    await rls_probe_session.become_probe(organization_id=None, mode="strict")
    count = (
        await session.execute(text("SELECT count(*) FROM org_provider_credentials"))
    ).scalar_one()
    assert count == 0
    with pytest.raises(DBAPIError):
        await session.execute(
            text(
                "INSERT INTO org_provider_credentials (id, organization_id, provider, label, "
                "encrypted_secret, encryption_key_id, encryption_algorithm, secret_fingerprint, "
                "secret_last4) VALUES (:id, :org, 'openai', 'x', 'c', 'k', 'a', 'f', 'abcd')"
            ),
            {"id": uuid4(), "org": org.id},
        )
