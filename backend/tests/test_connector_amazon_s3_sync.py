"""Every scenario of the simulated services for Amazon S3, through the real sync engine.

``World.connect`` signs in through OAuth, which Amazon S3 does not have. Until Rudix has a way
to enter an access key, this file stores the key as such a sign-in would: in the encrypted
vault. Everything after that is the shared simulation. Remove the file when ``World.connect``
can do this.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from structlog.testing import capture_logs

from app.domains.connectors.schemas.credentials import ServiceAccountCredentialPayload
from app.domains.connectors.services.connector_service import ConnectorPlatformService
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.models.connector import ConnectorConnection
from app.models.connector_credential import ConnectorCredential
from app.models.enums import ConnectorSyncRunStatus
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.connector_simulation import test_changes as changes
from tests.connector_simulation import test_check as checks
from tests.connector_simulation import test_customers as customers
from tests.connector_simulation import test_live_check as live_check
from tests.connector_simulation import test_trouble as trouble
from tests.connector_simulation.conftest import leaks
from tests.connector_simulation.providers.amazon_s3 import AmazonS3
from tests.connector_simulation.service import Service
from tests.connector_simulation.wire import Fault
from tests.connector_simulation.world import Tenant, World, open_world

pytestmark = pytest.mark.timeout(60)
KEY = "amazon_s3"


class KeyWorld(World):
    """Connects with an access key."""

    async def connect(self, service: Service, *, code: str = "") -> Tenant:
        assert isinstance(service, AmazonS3) and not code
        self.internet.peers.append(service)
        async with self.sessions() as session, session.begin():
            org = Organization(name=service.name, slug=f"sim-{uuid4().hex[:10]}")
            session.add(org)
            await session.flush()
            user = User(
                organization_id=org.id,
                external_auth_id=f"sim-{uuid4()}",
                email=f"{uuid4().hex[:8]}@rudix.example.test",
            )
            session.add(user)
            await session.flush()
            session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="admin"))
            connection = await ConnectorPlatformService().create_connection(
                session,
                organization_id=org.id,
                provider_key=KEY,
                display_name="Bucket",
                created_by_user_id=user.id,
            )
            await self._store(session, connection, service)
            await self.setup.change(
                session,
                organization_id=org.id,
                connection_id=connection.id,
                user_id=user.id,
                settings=dict(service.settings),
            )
        return Tenant(service, org.id, user.id, connection.id, self.adapters[KEY])

    async def sign_in_again(self, tenant: Tenant) -> None:
        assert isinstance(tenant.service, AmazonS3)
        tenant.service.auth.renew()
        async with self.sessions() as session, session.begin():
            connection = await session.get_one(ConnectorConnection, tenant.connection_id)
            await self._store(session, connection, tenant.service)

    async def _store(
        self, session: Any, connection: ConnectorConnection, service: AmazonS3
    ) -> None:
        previous = await self.engine.repository.get_current_credential(
            session, organization_id=connection.organization_id, connection_id=connection.id
        )
        kept = (previous.metadata_json or {}) if previous is not None else {}
        await ConnectorCredentialVault().store(
            session,
            connection=connection,
            payload=ServiceAccountCredentialPayload(service_account_json=service.account()),
            metadata={**kept, "provider_key": KEY},
        )


@pytest_asyncio.fixture
async def world(
    sqlite_template_db: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> AsyncIterator[World]:
    with capture_logs() as events, caplog.at_level(logging.INFO):
        async with open_world(sqlite_template_db, tmp_path, monkeypatch, [KEY]) as value:
            keyed = KeyWorld(**vars(value))
            yield keyed
    logged = f"{events}\n{caplog.text}"
    problems = [*keyed.internet.problems, *leaks(keyed, logged)]
    # Names of files are the names of the bucket's paths.
    problems += [f"{name} was logged" for name in ("Holidays", "Sick leave") if name in logged]
    assert not problems, "\n".join(dict.fromkeys(problems))


SCENARIOS: list[tuple[Any, dict[str, Any]]] = [
    (changes.test_first_sync_finds_everything, {}),
    (changes.test_quiet_syncs_do_nothing, {}),
    *((changes.test_change_arrives, {"change": change}) for change in AmazonS3.arrives),
    *((changes.test_stop_and_go_on, {"page": page}) for page in range(1, AmazonS3.pages + 1)),
    (changes.test_stop_and_go_on_with_changes, {}),
    (checks.test_healthy_connection, {}),
    (checks.test_revoked_access, {}),
    *(
        (checks.test_service_in_trouble, {"kind": kind})
        for kind in ("503", "timeout", "html", "drip")
    ),
    (customers.test_two_customers_at_the_same_time, {}),
    (customers.test_sign_in_and_sign_out, {}),
    *((trouble.test_outage, {"kind": kind}) for kind in trouble.OUTAGES),
    (trouble.test_one_outage_does_not_fail_the_run, {}),
    *((trouble.test_trouble_at_every_kind_of_call, {"trouble": kind}) for kind in ("503", "limit")),
    (trouble.test_revoked_access_asks_to_sign_in, {}),
    (trouble.test_endless_pages_end, {}),
    *((trouble.test_strange_page, {"quirk": quirk}) for quirk in ("empty_page", "repeated_item")),
    (trouble.test_one_bad_item_does_not_stop_the_rest, {}),
    (trouble.test_missing_optional_fields, {}),
    (trouble.test_names_and_texts_of_the_world, {}),
    (trouble.test_slow_service_is_waited_for, {}),
    (trouble.test_answer_that_never_ends, {}),
    (live_check.test_live_check_reads_a_few_items, {}),
]


@pytest.mark.parametrize(
    ("scenario", "values"),
    SCENARIOS,
    ids=["-".join([row[0].__name__[5:], *map(str, row[1].values())]) for row in SCENARIOS],
)
async def test_scenario(world: World, scenario: Any, values: dict[str, Any]) -> None:
    await scenario(world, KEY, **values)


async def test_no_scenario_is_forgotten() -> None:
    """New shared scenarios must be added here; the ones left out do not apply."""
    shared = {
        value
        for module in (changes, checks, customers, trouble)
        for name, value in vars(module).items()
        if name.startswith("test_")
    }
    left_out = {
        checks.test_busy_service,
        customers.test_refused_code_makes_no_connection,
        customers.test_sources_to_choose_from,
        trouble.test_short_limit_is_waited_out,
        trouble.test_long_limit_puts_the_run_off,
        trouble.test_expired_token_is_refreshed_once,
        trouble.test_token_about_to_expire_is_refreshed_first,
    }
    assert shared - {scenario for scenario, _ in SCENARIOS} == left_out


async def test_slow_down_is_waited_out(world: World) -> None:
    service = AmazonS3("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [
        Fault(lambda call, clock: service.rate_limited(0), trouble.on_list(service))  # type: ignore[arg-type]
    ]
    result = await world.sync_ok(tenant)
    assert result.status == ConnectorSyncRunStatus.completed.value
    assert 60 <= world.internet.clock.ahead < 70
    await world.check(tenant)


async def test_another_folder_replaces_the_documents(world: World) -> None:
    service = AmazonS3("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    async with world.sessions() as session, session.begin():
        await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings={"prefix": "handbook/travel"},
        )
    kept = {f"handbook/travel/{name}.txt" for name in ("Flights", "Hotels")}
    service.expected = {
        item: want for item, want in service.expected.items() if item in map(service._id, kept)
    }
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_the_key_is_stored_encrypted_only(world: World) -> None:
    service = AmazonS3("alpha")
    await world.connect(service)
    async with world.sessions() as session:
        for table in (ConnectorCredential.__tablename__, ConnectorConnection.__tablename__):
            rows = str((await session.execute(text(f"SELECT * FROM {table}"))).all())
            assert service.auth.key_id not in rows
            assert service.auth.access not in rows
