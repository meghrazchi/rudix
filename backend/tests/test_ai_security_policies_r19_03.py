# ruff: noqa: I001
"""Detection policy API and migration (1.9.0, R19-03)."""

from tests.cov_http3_support import seed_org, seed_user

from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai_security.detectors import registry
from app.models.ai_security import AiSecurityIssue, AiSecurityIssueEvent, AiSecurityPolicy
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from tests.ai_security_support import FakePostgresOp, load_migration

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/ai-security/policies"
MINE = {
    "name": "Strict harvesting",
    "detector": "data_harvesting",
    "enabled": True,
    "severity": "low",
    "thresholds": {"max_documents": 10},
    "action": "alert",
}
MIGRATION = "20261220_0003_ai_security_policies"


async def test_a_new_organization_gets_the_builtin_policies_in_record_mode(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)
    body = (await cov_client.get(BASE, headers=headers)).json()
    assert {item["detector"] for item in body["items"]} == {
        detector.key.value for detector in registry.available()
    }
    assert all(item["is_builtin"] and item["enabled"] for item in body["items"])
    assert {item["action"] for item in body["items"]} == {"record"}
    harvesting = next(i for i in body["items"] if i["detector"] == "data_harvesting")
    assert harvesting["thresholds"]["max_documents"] == 200
    catalogue = {item["key"]: item for item in body["detectors"]}
    assert catalogue["restricted_topic"]["available"] is True
    assert catalogue["sensitive_output"]["available"] is False
    assert catalogue["sensitive_output"]["actions"] == []
    assert catalogue["data_harvesting"]["actions"] == ["record", "alert"]
    assert "max_documents" in catalogue["data_harvesting"]["threshold_schema"]["properties"]
    again = (await cov_client.get(BASE, headers=headers)).json()
    assert [item["id"] for item in again["items"]] == [item["id"] for item in body["items"]]


async def test_an_existing_organization_keeps_its_disabled_ones(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.owner)
    for detector, name, severity in load_migration(MIGRATION).BUILTIN:
        db_session.add(
            AiSecurityPolicy(
                organization_id=org.id,
                name=name,
                detector=detector,
                severity=severity,
                is_builtin=True,
                enabled=False,
            )
        )
    await db_session.commit()
    items = (await cov_client.get(BASE, headers=headers)).json()["items"]
    assert len(items) == 4 and not any(item["enabled"] for item in items)


async def test_create_and_update(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.security_admin)
    created = await cov_client.post(BASE, headers=headers, json=MINE)
    assert created.status_code == 201, created.text
    policy = created.json()
    assert policy["version"] == 1 and policy["thresholds"]["max_collections"] == 20
    change = {key: value for key, value in MINE.items() if key != "detector"}
    url = f"{BASE}/{policy['id']}"
    changed = await cov_client.put(url, headers=headers, json={**change, "version": 1})
    assert changed.status_code == 200 and changed.json()["version"] == 2
    stale = await cov_client.put(url, headers=headers, json={**change, "version": 1})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "policy_changed"
    duplicate = await cov_client.post(BASE, headers=headers, json=MINE)
    assert duplicate.status_code == 409
    logged = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.resource_id == UUID(policy["id"]))
            )
        )
        .scalars()
        .all()
    )
    assert {row.action for row in logged} == {
        "ai_security.policy.created",
        "ai_security.policy.updated",
    }


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"detector": "sensitive_output"}, "detector_unavailable"),
        ({"action": "block"}, "action_unavailable"),
        ({"action": "require_approval"}, "action_unavailable"),
        ({"applies_to": "listed"}, "agents_not_listable"),
        ({"thresholds": {"max_documents": 0}}, "invalid_thresholds"),
        ({"thresholds": {"unknown": 1}}, "invalid_thresholds"),
    ],
)
async def test_refused_policies(
    cov_client: AsyncClient, db_session: AsyncSession, change: dict[str, Any], code: str
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.owner)
    response = await cov_client.post(BASE, headers=headers, json={**MINE, **change})
    assert response.status_code == 422 and response.json()["detail"]["code"] == code
    blank = await cov_client.post(BASE, headers=headers, json={**MINE, "name": "  "})
    assert blank.status_code == 422


async def test_the_number_of_policies_is_limited(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.owner)
    monkeypatch.setattr(settings, "ai_security_max_policies", 1)
    assert (await cov_client.post(BASE, headers=headers, json=MINE)).status_code == 201
    more = await cov_client.post(BASE, headers=headers, json={**MINE, "name": "Two"})
    assert more.json()["detail"]["code"] == "policy_limit"


@pytest.mark.isolation
async def test_roles_and_other_organizations(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, other = await seed_org(db_session), await seed_org(db_session)
    _, owner = await seed_user(db_session, org, OrganizationRole.owner)
    _, admin = await seed_user(db_session, org, OrganizationRole.admin)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, stranger = await seed_user(db_session, other, OrganizationRole.owner)
    assert (await cov_client.get(BASE, headers=member)).status_code == 403
    assert (await cov_client.get(BASE, headers=admin)).status_code == 200
    assert (await cov_client.post(BASE, headers=admin, json=MINE)).status_code == 403
    policy = (await cov_client.post(BASE, headers=owner, json=MINE)).json()
    theirs = (await cov_client.get(BASE, headers=stranger)).json()["items"]
    assert policy["id"] not in {item["id"] for item in theirs}
    change = {key: value for key, value in MINE.items() if key != "detector"} | {"version": 1}
    for policy_id in (policy["id"], uuid4()):
        response = await cov_client.put(f"{BASE}/{policy_id}", headers=stranger, json=change)
        assert response.status_code == 404


def test_migration_on_sqlite_seeds_disabled_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration(MIGRATION)
    assert {
        (d.key.value, d.default_name, d.default_severity.value)
        for d in registry.available()
        if d.key.value != "restricted_topic"  # seeded by 20261220_0006
    } == set(migration.BUILTIN)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE users (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("INSERT INTO organizations VALUES ('a'), ('b')"))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        rows = connection.execute(
            sa.text("SELECT organization_id, enabled, action FROM ai_security_policies")
        ).all()
        assert len(rows) == 8 and {(row[1], row[2]) for row in rows} == {(0, "record")}
        inspector = sa.inspect(connection)
        for model in (AiSecurityPolicy, AiSecurityIssue, AiSecurityIssueEvent):
            table = model.__table__
            columns = {item["name"]: item for item in inspector.get_columns(table.name)}
            assert set(columns) == set(table.columns.keys())
            assert all(columns[c.name]["nullable"] == c.nullable for c in table.columns)
            assert {i["name"] for i in inspector.get_indexes(table.name)} == {
                i.name for i in table.indexes
            }
        migration.downgrade()
        assert set(sa.inspect(connection).get_table_names()) == {"organizations", "users"}


def test_migration_adds_tenant_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration(MIGRATION)
    recorder = FakePostgresOp()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    text = "\n".join(recorder.statements)
    for table in migration.STRICT_TABLES:
        assert f"{table} ENABLE ROW LEVEL SECURITY" in text
    migration.downgrade()
