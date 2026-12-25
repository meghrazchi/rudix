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

from app.application.ai_security import gate
from app.core.config import settings
from app.domains.ai_security.detectors import registry
from app.models.ai_security import AiSecurityIssue, AiSecurityIssueEvent, AiSecurityPolicy
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from app.models.webhook import Webhook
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
    assert all(item["available"] for item in catalogue.values())
    assert body["inline_guard_enabled"] is False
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


async def test_blocking_needs_the_guard_and_a_detector_that_can(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate.forget_all()
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", True)
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.owner)
    body = (await cov_client.get(BASE, headers=headers)).json()
    actions = {item["key"]: item["actions"] for item in body["detectors"]}
    everything = ["record", "alert", "require_approval", "block"]
    assert body["inline_guard_enabled"] is True and actions["sensitive_output"] == everything
    assert actions["data_harvesting"] == ["record", "alert"]
    refused = await cov_client.post(BASE, headers=headers, json={**MINE, "action": "block"})
    assert refused.json()["detail"]["code"] == "action_unavailable"
    wanted = {**MINE, "detector": "sensitive_output", "thresholds": {}, "action": "block"}
    created = await cov_client.post(BASE, headers=headers, json=wanted)
    assert created.status_code == 201 and created.json()["action"] == "block"
    # With the guard off again the policy can be changed, but not towards another held action.
    monkeypatch.setattr(settings, "feature_enable_ai_security_inline_guard", False)
    gate.forget_all()
    change = {key: value for key, value in wanted.items() if key != "detector"}
    url = f"{BASE}/{created.json()['id']}"
    other = {**change, "version": 1, "action": "require_approval"}
    assert (await cov_client.put(url, headers=headers, json=other)).status_code == 422
    disabled = await cov_client.put(
        url, headers=headers, json={**change, "version": 1, "enabled": False}
    )
    assert disabled.status_code == 200 and disabled.json()["enabled"] is False
    gate.forget_all()


async def test_a_detector_that_is_not_built_is_refused(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    kept = {k: v for k, v in registry._detectors.items() if k != "sensitive_output"}
    monkeypatch.setattr(registry, "_detectors", kept)
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.owner)
    refused = await cov_client.post(
        BASE, headers=headers, json={**MINE, "detector": "sensitive_output"}
    )
    assert refused.json()["detail"]["code"] == "detector_unavailable"
    catalogue = (await cov_client.get(BASE, headers=headers)).json()["detectors"]
    (missing,) = [item for item in catalogue if not item["available"]]
    assert missing["key"] == "sensitive_output" and missing["actions"] == []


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


def test_the_outbound_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration("20261220_0008_outbound_guard")
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        for table in ("chat_shares", "webhooks"):
            connection.execute(sa.text(f"CREATE TABLE {table} (id CHAR(32) PRIMARY KEY)"))
        columns = "id, organization_id, name, detector, is_builtin, enabled, severity, thresholds"
        connection.execute(
            sa.text(
                f"CREATE TABLE ai_security_policies ({columns}, applies_to, agent_ids, action, "
                "version)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO ai_security_policies (organization_id, name, is_builtin) VALUES "
                "('a', 'Broad sharing', 1), ('a', 'x', 1), ('b', 'mine', 0), "
                "('c', 'Broad sharing', 1), ('c', 'Sensitive data in output', 0)"
            )
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        seeded = connection.execute(
            sa.text(
                "SELECT organization_id, name, enabled, severity, action FROM ai_security_policies "
                "WHERE detector = 'sensitive_output'"
            )
        ).all()
        detector = registry.get("sensitive_output")
        assert detector is not None
        assert [tuple(row) for row in seeded] == [
            ("a", detector.default_name, 0, detector.default_severity.value, "record")
        ]
        names = {
            table: {item["name"] for item in sa.inspect(connection).get_columns(table)}
            for table in ("chat_shares", "webhooks")
        }
        assert names["chat_shares"] == {"id", "content_until"}
        assert names["webhooks"] - {"id"} == {
            "encrypted_secret",
            "encryption_key_id",
            "encryption_algorithm",
            "secret_fingerprint",
        } and names["webhooks"] <= set(Webhook.__table__.columns.keys())
        migration.downgrade()
        inspector = sa.inspect(connection)
        assert [len(inspector.get_columns(t)) for t in ("chat_shares", "webhooks")] == [1, 1]
        left = connection.execute(sa.text("SELECT count(*) FROM ai_security_policies"))
        assert left.scalar_one() == 5
    recorder = FakePostgresOp()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    migration.downgrade()
    assert recorder.statements.count("SET LOCAL lock_timeout = '5s'") == 2


def test_migration_on_sqlite_seeds_disabled_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration(MIGRATION)
    assert {
        (d.key.value, d.default_name, d.default_severity.value)
        for d in registry.available()
        # seeded by 20261220_0006 and 20261220_0008
        if d.key.value not in ("restricted_topic", "sensitive_output")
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
            later = {"source"} if model is AiSecurityIssue else set()  # 20261220_0009
            assert set(columns) == set(table.columns.keys()) - later
            assert all(
                columns[c.name]["nullable"] == c.nullable
                for c in table.columns
                if c.name in columns
            )
            assert {i["name"] for i in inspector.get_indexes(table.name)} == {
                i.name for i in table.indexes if i.name != "idx_ai_security_issues_org_created"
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
