# ruff: noqa: I001
"""Content detector API, migration, and the restricted topic policy (1.9.0, R19-05)."""

from tests.cov_http3_support import seed_org, seed_user

from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from threading import current_thread, main_thread
from types import SimpleNamespace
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
from app.domains.ai_security.detectors.base import EventFact, Window
from app.domains.ai_security.detectors.content import RestrictedTopic, RestrictedTopicThresholds
from app.domains.ai_security.repositories.content_detectors import ContentDetectorRepository
from app.domains.ai_security.services import content_detector_service as service
from app.models.ai_content import ContentDetector, ContentFinding, DataScanPolicy, DataScanRun
from app.models.ai_response_policy import OrgAiResponsePolicy
from app.models.enums import OrganizationRole
from app.models.usage import AuditLog
from tests.ai_content_support import SSN, SSN_TEXT, fake_models, topic_config
from tests.ai_security_support import FakePostgresOp, load_migration

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/content-detectors"
REGEX = {
    "kind": "regex",
    "name": "Case numbers",
    "config": {
        "pattern": r"CASE-\d{4}",
        "positive_examples": ["CASE-1234"],
        "negative_examples": ["CASE-12"],
    },
}


async def _owner(session: AsyncSession) -> tuple[Any, dict[str, str]]:
    org = await seed_org(session)
    _, headers = await seed_user(session, org, OrganizationRole.owner)
    return org, headers


async def test_the_builtin_detector_exists_once(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, headers = await _owner(db_session)
    first = (await cov_client.get(BASE, headers=headers)).json()["items"]
    again = (await cov_client.get(BASE, headers=headers)).json()["items"]
    assert [item["kind"] for item in first] == ["builtin_pii"] and first == again
    refused = await cov_client.post(
        BASE, headers=headers, json={"kind": "builtin_pii", "name": "Second"}
    )
    assert refused.json()["detail"]["code"] == "builtin_detector"


async def test_create_update_and_audit(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    _, headers = await _owner(db_session)
    created = await cov_client.post(BASE, headers=headers, json=REGEX)
    assert created.status_code == 201, created.text
    detector = created.json()
    assert (detector["version"], detector["config"]["ignore_case"]) == (1, False)
    url = f"{BASE}/{detector['id']}"
    change = {"name": "Cases", "config": REGEX["config"], "enabled": False, "version": 1}
    changed = await cov_client.put(url, headers=headers, json=change)
    assert changed.status_code == 200, changed.text
    assert (changed.json()["version"], changed.json()["enabled"]) == (2, False)
    stale = await cov_client.put(url, headers=headers, json=change)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "detector_changed"
    await cov_client.post(BASE, headers=headers, json=REGEX)
    twice = await cov_client.post(BASE, headers=headers, json=REGEX)
    assert twice.status_code == 409 and twice.json()["detail"]["code"] == "detector_exists"
    stmt = select(AuditLog).where(AuditLog.resource_id == UUID(detector["id"]))
    logged = (await db_session.execute(stmt)).scalars().all()
    assert {row.action.rsplit(".", 1)[1] for row in logged} == {"created", "updated"}
    assert not any("CASE" in str(row.metadata_json) for row in logged)


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        ({**REGEX, "blocks_answers": True}, "blocks_answers_needs_topic"),
        ({**REGEX, "config": {**REGEX["config"], "pattern": "("}}, "invalid_pattern"),
        ({**REGEX, "converted_from_blocked_topic": "layoffs"}, "blocked_topic_not_found"),
        (
            {
                "kind": "topic",
                "name": "T",
                "config": topic_config(),
                "converted_from_blocked_topic": "layoffs",
            },
            "blocked_topic_not_found",
        ),
    ],
)
async def test_refused_detectors(
    cov_client: AsyncClient, db_session: AsyncSession, payload: dict[str, Any], code: str
) -> None:
    _, headers = await _owner(db_session)
    response = await cov_client.post(BASE, headers=headers, json=payload)
    assert response.status_code == 422 and response.json()["detail"]["code"] == code
    blank = await cov_client.post(BASE, headers=headers, json={**REGEX, "name": " "})
    assert blank.status_code == 422


async def test_a_blocked_topic_becomes_a_topic_detector(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, headers = await _owner(db_session)
    db_session.add(
        OrgAiResponsePolicy(
            organization_id=org.id, policy_name="P", is_active=True, blocked_topics_json=["Layoffs"]
        )
    )
    await db_session.commit()
    created = await cov_client.post(
        BASE,
        headers=headers,
        json={
            "kind": "topic",
            "name": "Layoffs",
            "config": topic_config(),
            "converted_from_blocked_topic": " layoffs",
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["blocks_answers"] is True


async def test_the_number_of_detectors_is_limited(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, headers = await _owner(db_session)
    monkeypatch.setattr(settings, "ai_security_max_content_detectors", 2)
    assert (await cov_client.post(BASE, headers=headers, json=REGEX)).status_code == 201
    more = await cov_client.post(BASE, headers=headers, json={**REGEX, "name": "Two"})
    assert more.json()["detail"]["code"] == "detector_limit"


async def test_a_pattern_is_checked_in_a_thread_before_the_row_is_locked(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Finding 11: a slow pattern stops neither the event loop nor other editors."""
    _, headers = await _owner(db_session)
    created = (await cov_client.post(BASE, headers=headers, json=REGEX)).json()
    steps: list[tuple[str, bool]] = []
    check, read = service.checked_config, ContentDetectorRepository.get

    def checked(*args: Any) -> Any:
        steps.append(("check", current_thread() is main_thread()))
        return check(*args)

    async def get(self: Any, *args: Any, lock: bool = False, **values: Any) -> Any:
        steps.append(("lock" if lock else "read", True))
        return await read(self, *args, lock=lock, **values)

    monkeypatch.setattr(service, "checked_config", checked)
    monkeypatch.setattr(ContentDetectorRepository, "get", get)
    change = {"name": "Cases", "config": REGEX["config"], "enabled": True, "version": 1}
    changed = await cov_client.put(f"{BASE}/{created['id']}", headers=headers, json=change)
    assert changed.status_code == 200, changed.text
    assert steps == [("read", True), ("check", False), ("lock", True)]


async def test_a_detector_deleted_during_the_check_is_not_found(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, headers = await _owner(db_session)
    created = (await cov_client.post(BASE, headers=headers, json=REGEX)).json()
    read = ContentDetectorRepository.get

    async def get(self: Any, *args: Any, lock: bool = False, **values: Any) -> Any:
        return None if lock else await read(self, *args, lock=lock, **values)

    monkeypatch.setattr(ContentDetectorRepository, "get", get)
    change = {"name": "Cases", "config": REGEX["config"], "enabled": True, "version": 1}
    gone = await cov_client.put(f"{BASE}/{created['id']}", headers=headers, json=change)
    assert gone.status_code == 404


async def test_the_test_route_returns_counts_only(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, headers = await _owner(db_session)
    [builtin] = (await cov_client.get(BASE, headers=headers)).json()["items"]
    url = f"{BASE}/{builtin['id']}/test"
    found = await cov_client.post(url, headers=headers, json={"text": SSN_TEXT})
    assert found.json() == {
        "detector_id": builtin["id"],
        "detector_version": 1,
        "matched": True,
        "count": 3,
        "confidence": "high",
        "categories": {"ssn": 3},
        "error": None,
    }
    clean = (await cov_client.post(url, headers=headers, json={"text": "none"})).json()
    assert (clean["matched"], clean["confidence"]) == (False, None)
    output = capsys.readouterr()
    assert SSN not in found.text + caplog.text + output.out + output.err
    for model in (ContentFinding, AuditLog):
        rows = (await db_session.execute(select(model))).scalars().all()
        assert not any(SSN in str(vars(row)) for row in rows)
    fake_models(monkeypatch)
    slow = {**REGEX["config"], "pattern": r"(a|aa)+$", "positive_examples": ["aa"]}
    detector = (await cov_client.post(BASE, headers=headers, json={**REGEX, "config": slow})).json()
    monkeypatch.setattr(settings, "ai_security_regex_timeout_ms", 30)
    stopped = await cov_client.post(
        f"{BASE}/{detector['id']}/test", headers=headers, json={"text": "a" * 60 + "b"}
    )
    assert (stopped.json()["error"], stopped.json()["matched"]) == ("timeout", False)


@pytest.mark.isolation
async def test_roles_and_other_organizations(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, owner = await _owner(db_session)
    _, admin = await seed_user(db_session, org, OrganizationRole.admin)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, stranger = await _owner(db_session)
    detector = (await cov_client.post(BASE, headers=owner, json=REGEX)).json()
    url = f"{BASE}/{detector['id']}"
    change = {"name": "X", "config": REGEX["config"], "version": 1}
    assert (await cov_client.get(BASE, headers=member)).status_code == 403
    assert (await cov_client.get(BASE, headers=admin)).status_code == 200
    assert (await cov_client.post(BASE, headers=admin, json=REGEX)).status_code == 403
    assert (await cov_client.put(url, headers=admin, json=change)).status_code == 403
    denied = await cov_client.post(f"{url}/test", headers=admin, json={"text": "x"})
    assert denied.status_code == 403
    theirs = (await cov_client.get(BASE, headers=stranger)).json()["items"]
    assert detector["id"] not in {item["id"] for item in theirs}
    for detector_id in (detector["id"], uuid4()):
        other = f"{BASE}/{detector_id}"
        assert (await cov_client.put(other, headers=stranger, json=change)).status_code == 404
        tested = await cov_client.post(f"{other}/test", headers=stranger, json={"text": "x"})
        assert tested.status_code == 404


def test_restricted_topic_detector() -> None:
    layoffs, deals = uuid4(), uuid4()
    event = EventFact(
        id=uuid4(),
        sequence=1,
        occurred_at=datetime.now(UTC),
        surface="web",
        kind="generate",
        restricted_topic_ids=frozenset({layoffs, deals}),
        high_confidence_topic_ids=frozenset({deals}),
    )
    detector = RestrictedTopic()

    def fires(**thresholds: Any) -> bool:
        return (
            detector.evaluate(Window.of([event]), RestrictedTopicThresholds(**thresholds), {})
            is not None
        )

    assert fires() and fires(min_confidence="high") and fires(topic_ids=[layoffs])
    assert not fires(min_confidence="high", topic_ids=[layoffs])
    assert not fires(topic_ids=[uuid4()])


def _sqlite(migration: Any, monkeypatch: pytest.MonkeyPatch, connection: Any) -> None:
    monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))


def test_migrations_on_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    tables = load_migration("20261220_0005_content_detectors")
    columns = load_migration("20261220_0006_restricted_topics_and_ai_restriction")
    index = load_migration("20261220_0007_restricted_documents_index")
    attempts = load_migration("20261220_0010_data_scan_attempts")
    engine = sa.create_engine("sqlite://")
    parents = ("organizations", "users", "documents", "document_versions")
    with engine.begin() as connection:
        for name in parents:
            connection.execute(sa.text(f"CREATE TABLE {name} (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("ALTER TABLE documents ADD COLUMN organization_id CHAR(32)"))
        connection.execute(sa.text("CREATE TABLE ai_activity_events (id CHAR(32))"))
        connection.execute(
            sa.text("CREATE TABLE ai_security_engine_state (processed_sequence BIGINT)")
        )
        connection.execute(sa.text("INSERT INTO ai_security_engine_state VALUES (7)"))
        connection.execute(
            sa.text(
                "CREATE TABLE ai_security_policies (id, organization_id, name, detector, "
                "is_builtin, enabled, severity, thresholds, applies_to, agent_ids, action, version)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO ai_security_policies (organization_id, name, is_builtin) VALUES "
                "('a', 'Broad sharing', 1), ('a', 'x', 1), ('b', 'mine', 0), "
                "('c', 'Broad sharing', 1), ('c', 'Restricted topic', 0)"
            )
        )
        for migration in (tables, columns, index, attempts):
            _sqlite(migration, monkeypatch, connection)
            migration.upgrade()
        inspector = sa.inspect(connection)
        for model in (ContentDetector, DataScanPolicy, ContentFinding, DataScanRun):
            table = model.__table__
            found = {item["name"]: item for item in inspector.get_columns(table.name)}
            assert set(found) == set(table.columns.keys())
            assert all(found[c.name]["nullable"] == c.nullable for c in table.columns)
            assert {i["name"] for i in inspector.get_indexes(table.name)} == {
                i.name for i in table.indexes
            }
        seeded = connection.execute(
            sa.text(
                "SELECT organization_id, enabled, action FROM ai_security_policies "
                "WHERE detector = 'restricted_topic'"
            )
        ).all()
        assert [tuple(row) for row in seeded] == [("a", 0, "record")]
        assert {"restricted_from_ai", "data_scanned_at"} <= {
            item["name"] for item in inspector.get_columns("documents")
        }
        topics = connection.execute(
            sa.text("SELECT topics_sequence, topics_dispatched_at FROM ai_security_engine_state")
        )
        assert topics.one() == (7, None)
        assert [item["name"] for item in inspector.get_indexes("documents")] == [index.INDEX]
        for migration in (attempts, index, columns, tables):
            migration.downgrade()
        left = sa.inspect(connection)
        assert set(left.get_table_names()) == {
            *parents,
            "ai_activity_events",
            "ai_security_policies",
            "ai_security_engine_state",
        }
        assert {item["name"] for item in left.get_columns("documents")} == {"id", "organization_id"}


def test_migrations_on_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    tables = load_migration("20261220_0005_content_detectors")
    recorder = FakePostgresOp()
    monkeypatch.setattr(tables, "op", recorder)
    tables.upgrade()
    text = "\n".join(recorder.statements)
    for table in tables.STRICT_TABLES:
        assert f"{table} ENABLE ROW LEVEL SECURITY" in text
    tables.downgrade()


@pytest.mark.parametrize(("valid", "dropped"), [(False, True), (True, False), (None, False)])
def test_an_interrupted_index_build_is_repaired(
    monkeypatch: pytest.MonkeyPatch, valid: bool | None, dropped: bool
) -> None:
    """The columns are in a revision of their own, in one transaction, so a build that was
    cut off can be run again; the INVALID index it left behind is dropped first."""
    columns = load_migration("20261220_0006_restricted_topics_and_ai_restriction")
    migration = load_migration("20261220_0007_restricted_documents_index")
    source = Path(str(columns.__file__)).read_text()
    assert "autocommit_block" not in source and "create_index" not in source

    class Recorder(FakePostgresOp):
        def get_bind(self) -> Any:
            return SimpleNamespace(
                dialect=SimpleNamespace(name="postgresql"), scalar=lambda *_: valid
            )

        def get_context(self) -> Any:
            return SimpleNamespace(autocommit_block=nullcontext)

        def create_index(self, name: str, *_: Any, **options: Any) -> None:
            assert options["postgresql_concurrently"] and options["if_not_exists"]
            self.statements.append(f"CREATE {name}")

    recorder = Recorder()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    assert ("DROP INDEX" in "\n".join(recorder.statements)) is dropped
    assert f"CREATE {migration.INDEX}" in recorder.statements
    assert recorder.statements[-1] == "RESET statement_timeout"
    migration.downgrade()
    assert "DROP INDEX CONCURRENTLY" in recorder.statements[-2]
