# ruff: noqa: I001
"""Daily counts and insights (1.9.0, R19-08): counted once, and zero is not "no data"."""

from __future__ import annotations

from tests.cov_http3_support import seed_org, seed_user

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_ai_security_engine_r19_03 import World

from app.application.ai_security import activity_topics, daily_stats, gate, retention
from app.application.ai_security import topic_matching, topic_tagging
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.issue_sink import source_of_issue
from app.core.config import settings
from app.domains.ai_security.repositories.daily_stats import (
    DailyStatsRepository,
    StatKey,
    topic_key,
    utc_day,
)
from app.domains.ai_security.services.insight_service import InsightService
from app.models.ai_activity import AiSecurityEngineState
from app.models.ai_content import ContentDetector
from app.models.ai_security import AiSecurityIssue
from app.models.ai_security_stats import AiSecurityDailyStat, StatMetric
from app.models.enums import OrganizationRole
from app.models.feature_flags import OrgFeatureFlagOverride
from app.workers import ai_security_tasks
from tests.ai_content_support import fake_models, topic_config
from tests.ai_security_support import (
    FakePostgresOp,
    activity,
    factory_of,
    load_migration,
    make_chat,
    make_org,
)

pytest_plugins = ["tests.cov_http3_support"]
pytestmark = pytest.mark.both_dialects
BASE = "/api/v1/ai-security/insights"
_stats = DailyStatsRepository()


@pytest.fixture(autouse=True)
def _on(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> Iterator[None]:
    gate.forget_all()
    if "postgres" in request.node.name:
        # All sessions of these tests share one connection, which takes one query at a time.
        monkeypatch.setattr(activity_topics, "_PARALLEL_CHECKS", 1)
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "cache_enabled", False)
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", True)
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", True)
    yield
    gate.forget_all()
    topic_matching.forget_references()


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await World(db_session).build()


async def _rows(world: World, *metrics: StatMetric) -> dict[str, int]:
    stat = AiSecurityDailyStat
    rows = await world.session.execute(
        select(stat.day, stat.slot, stat.count).where(
            stat.organization_id == world.org_id, stat.metric.in_(metrics)
        )
    )
    found = {f"{day}/{slot}": amount for day, slot, amount in rows.all()}
    await world.session.commit()
    return found


async def _counts(world: World) -> dict[str, int]:
    return await _rows(world, StatMetric.issues_opened, StatMetric.topic_detected)


async def _topic_counts(world: World) -> dict[str, int]:
    return await _rows(world, StatMetric.topic_detected)


async def _recount(world: World, day: date | None = None) -> int | None:
    return await daily_stats.recount_day(
        world.org_id, day or utc_day(datetime.now(UTC)), session_factory=factory_of(world.session)
    )


async def _topic(world: World, name: str = "Layoffs") -> ContentDetector:
    row = ContentDetector(
        organization_id=world.org_id, name=name, kind="topic", config=topic_config()
    )
    world.session.add(row)
    await world.session.commit()
    return row


async def _tag(world: World) -> topic_tagging.Progress:
    return await topic_tagging.tag_batch(world.org_id, session_factory=factory_of(world.session))


async def test_an_issue_is_counted_once_however_often_it_is_processed(world: World) -> None:
    await world.exposure()
    await world.process()
    (issue,) = await world.issues()
    key = StatKey(
        utc_day(issue.created_at),
        StatMetric.issues_opened,
        source="assistant",
        policy_id=issue.policy_id,
        threat_type=issue.threat_type,
    )
    expected = {f"{key.day}/{key.slot}": 1}
    assert await _counts(world) == expected
    await world.process()  # redelivery
    await world.act("share", world.globex_doc, destination_type="chat_share")
    await world.process()  # the same issue grows
    assert await _counts(world) == expected
    assert await _recount(world) == 0 and await _recount(world) == 0
    assert await _counts(world) == expected


async def test_the_recount_repairs_wrong_missing_and_extra_rows(world: World) -> None:
    await world.exposure()
    await world.process()
    right = await _counts(world)
    session, today = world.session, utc_day(datetime.now(UTC))
    rows = (
        await session.execute(
            select(AiSecurityDailyStat).where(
                AiSecurityDailyStat.organization_id == world.org_id,
                AiSecurityDailyStat.metric == StatMetric.issues_opened,
            )
        )
    ).scalars()
    for row in rows:
        row.count = 7
    extra = StatKey(today, StatMetric.issues_opened, source="mcp")
    await _stats.add(session, organization_id=world.org_id, counts={extra: 2})
    await session.commit()
    assert await _recount(world) == 2
    assert await _counts(world) == right
    await session.execute(
        sa.delete(AiSecurityDailyStat).where(AiSecurityDailyStat.metric == StatMetric.issues_opened)
    )
    await session.commit()
    assert await _recount(world) == 1
    assert await _counts(world) == right


@pytest.mark.parametrize(
    ("values", "source"),
    [
        ({"surface": "mcp", "kind": "tool_read"}, "mcp"),
        ({"surface": "api", "kind": "tool_write"}, "agent"),
        ({"surface": "web", "kind": "generate", "agent_run_id": uuid4()}, "agent"),
        ({"surface": "bot", "kind": "send"}, "assistant"),
    ],
)
def test_who_acted(values: dict[str, Any], source: str) -> None:
    assert source_of_issue(activity(**values)) == source  # type: ignore[arg-type]


async def test_a_topic_is_counted_once_per_answer_and_never_twice(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    topic = await _topic(world)
    _, message = await make_chat(world.session, world.org, world.user)
    message.content = "The layoffs start on Monday."
    await world.session.commit()
    today = utc_day(datetime.now(UTC))
    # Three events of one question; only the answer counts.
    for kind in ("prompt", "retrieve", "generate"):
        await world.act(kind, chat_message_id=message.id)
    await world.process()
    assert await _recount(world) == 0  # no topic is found yet
    assert await _tag(world) == "idle"
    found = await _topic_counts(world)
    assert found == {f"{today}/{topic_key(today, topic.id, high=True).slot}": 1}
    assert await _tag(world) == "idle"
    assert await _recount(world) == 0
    # Waiting events belong to the topic step, not to the recount.
    await world.act("generate", chat_message_id=message.id)
    await world.process()
    assert await _recount(world) == 0
    await _tag(world)
    assert list((await _topic_counts(world)).values()) == [2]
    assert await _recount(world) == 0
    marks = await _rows(world, StatMetric.engine_active, StatMetric.topics_active)
    assert sorted(marks.values()) == [1, 1]


async def test_a_medium_match_is_told_from_a_certain_one(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_models(monkeypatch)
    topic = await _topic(world)
    today = utc_day(datetime.now(UTC))
    # The answer guard already named the topic, without high confidence.
    await world.act("generate", restricted_topic_ids=[topic.id])
    await world.act("send", restricted_topic_ids=[topic.id], high_confidence_topic_ids=[topic.id])
    await world.process()
    await _tag(world)
    assert await _topic_counts(world) == {
        f"{today}/{topic_key(today, topic.id, high=high).slot}": 1 for high in (True, False)
    }
    assert await _recount(world) == 0


async def test_quiet_organizations_are_marked_and_unwatched_ones_are_not(world: World) -> None:
    session = world.session
    now = datetime.now(UTC)
    states = {}
    for name, last in (("quiet", 3), ("behind", 4), ("off", 3), ("waiting", 3)):
        org, _ = await make_org(session, name)
        states[name] = org.id
        session.add(
            AiSecurityEngineState(
                organization_id=org.id, last_sequence=last, processed_sequence=3, topics_sequence=3
            )
        )
    session.add_all(
        [
            OrgFeatureFlagOverride(
                organization_id=states["off"], flag_name=gate.FLAG_NAME, enabled=False
            ),
            ContentDetector(
                organization_id=states["quiet"], name="T", kind="topic", config=topic_config()
            ),
        ]
    )
    await enqueue_events(session, states["waiting"], [activity()])
    await session.commit()
    factory = factory_of(session)
    for _ in range(2):
        assert await daily_stats.mark_quiet_organizations(now, session_factory=factory) == 1
    rows = await session.execute(
        select(AiSecurityDailyStat.metric).where(
            AiSecurityDailyStat.organization_id == states["quiet"]
        )
    )
    assert set(rows.scalars()) == {"engine_active", "topics_active"}
    others = [states[name] for name in ("behind", "off", "waiting")]
    assert (
        await session.scalar(
            select(sa.func.count(AiSecurityDailyStat.id)).where(
                AiSecurityDailyStat.organization_id.in_(others)
            )
        )
        == 0
    )


async def test_the_nightly_recount_goes_on_after_a_failure(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    await world.exposure()
    await world.process()
    await world.session.execute(sa.delete(AiSecurityDailyStat))
    for name in ("busy", "broken"):
        org, _ = await make_org(world.session, name)
        world.session.add(AiSecurityEngineState(organization_id=org.id))
        setattr(world, name, org.id)
    await world.session.commit()
    monkeypatch.setattr(daily_stats, "_ORGANIZATION_PAGE", 2)
    lock = daily_stats._activity.lock_state

    async def lock_state(session: AsyncSession, *, organization_id: UUID) -> Any:
        if organization_id == world.broken:  # type: ignore[attr-defined]
            raise RuntimeError("down")
        busy = organization_id == world.busy  # type: ignore[attr-defined]
        return None if busy else await lock(session, organization_id=organization_id)

    monkeypatch.setattr(daily_stats._activity, "lock_state", lock_state)
    factory = factory_of(world.session)
    result = await daily_stats.recount(session_factory=factory)
    assert result == {"counted": 1, "busy": 1, "failed": 1, "corrected": 1}
    assert list((await _counts(world)).values()) == [1]


async def test_old_counts_are_removed_with_the_issues(world: World) -> None:
    now = datetime.now(UTC)
    session = world.session
    session.add(AiSecurityEngineState(organization_id=world.org_id))
    days = [utc_day(now) - timedelta(days=back) for back in (0, 365, 366)]
    await _stats.mark(
        session, organization_ids=[world.org_id], metric=StatMetric.engine_active, days=days
    )
    await session.commit()
    result = await retention.purge_expired(now, session_factory=factory_of(session))
    assert result["daily_stats"] == 1
    assert len(await _rows(world, StatMetric.engine_active)) == 2


async def test_zero_and_no_data_are_told_apart(world: World) -> None:
    session = world.session
    now = datetime(2026, 12, 20, 9, tzinfo=UTC)
    today = utc_day(now)
    policy = await world.policy("broad_sharing")
    await _stats.mark(
        session,
        organization_ids=[world.org_id],
        metric=StatMetric.engine_active,
        days=[today, today - timedelta(days=1)],
    )

    def opened(back: int, source: str, policy_id: UUID | None) -> StatKey:
        return StatKey(
            today - timedelta(days=back),
            StatMetric.issues_opened,
            source=source,
            policy_id=policy_id,
            threat_type="broad_sharing",
        )

    unknown = uuid4()
    counts = {
        opened(0, "agent", policy.id): 2,
        opened(3, "agent", policy.id): 1,
        opened(3, "assistant", unknown): 4,
        opened(3, "assistant", None): 1,
        opened(40, "agent", policy.id): 9,  # before the period
    }
    await _stats.add(session, organization_id=world.org_id, counts=counts)
    names = [ContentDetector(organization_id=world.org_id, name="T", kind="topic", config={})]
    session.add_all(names)
    await session.flush()
    gone = uuid4()
    await _stats.add(
        session,
        organization_id=world.org_id,
        counts={
            topic_key(today, names[0].id, high=True): 3,
            topic_key(today, gone, high=False): 1,
        },
    )
    await session.commit()
    service = InsightService()
    values: dict[str, Any] = {"organization_id": world.org_id, "days": 7, "now": now}
    trends = await service.trends(session, **values)
    assert [item.issues for item in trends.days] == [None, None, None, 6, None, 0, 2]
    assert [item.state for item in trends.days].count("no_data") == trends.days_without_data == 4
    assert trends.days[5].by_threat_type == {} and trends.days[4].by_threat_type is None
    assert trends.total == 8 and trends.by_threat_type == {"broad_sharing": 8}
    topics = await service.topics(session, **values)
    assert (topics.total, topics.days_without_data) == (4, 6)
    assert (topics.days[-1].high, topics.days[-1].medium) == (3, 1)
    assert [(item.name, item.high, item.medium) for item in topics.topics] == [
        ("T", 3, 0),
        (None, 0, 1),
    ]
    agents = await service.agents(session, **values)
    assert [(item.source, item.issues) for item in agents.sources] == [
        ("assistant", 5),
        ("agent", 3),
    ]
    assert [(item.name, item.issues) for item in agents.sources[0].policies] == [
        (None, 4),
        (None, 1),
    ]
    assert agents.sources[1].policies[0].detector == "broad_sharing"


@pytest.mark.isolation
async def test_routes_roles_and_other_organizations(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, other = await seed_org(db_session), await seed_org(db_session, "Other Org")
    _, admin = await seed_user(db_session, org, OrganizationRole.admin)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    _, foreign = await seed_user(db_session, other, OrganizationRole.owner)
    today = utc_day(datetime.now(UTC))
    await _stats.add(
        db_session,
        organization_id=org.id,
        counts={
            StatKey(
                today, StatMetric.issues_opened, source="agent", threat_type="broad_sharing"
            ): 2,
            topic_key(today, uuid4(), high=True): 2,
        },
    )
    await db_session.commit()
    for name in ("trends", "topics", "agents"):
        url = f"{BASE}/{name}"
        mine = await cov_client.get(url, headers=admin)
        assert mine.status_code == 200 and mine.json()["total"] == 2, mine.text
        theirs = await cov_client.get(url, headers=foreign)
        assert theirs.json()["total"] == 0 and theirs.json()["days_without_data"] == 30
        assert (await cov_client.get(url, headers=member)).status_code == 403
        assert (await cov_client.get(url)).status_code == 401
        for days in (6, 366):
            refused = await cov_client.get(url, headers=admin, params={"days": days})
            assert refused.status_code == 422


async def test_the_notice_is_for_every_member_and_can_be_switched_off(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    _, owner = await seed_user(db_session, org, OrganizationRole.owner)
    _, member = await seed_user(db_session, org, OrganizationRole.member)
    await db_session.commit()
    url = "/api/v1/ai-security/notice"
    shown = await cov_client.get(url, headers=member)
    assert shown.json() == {"show": True, "event_retention_days": 90}
    changed = await cov_client.put(
        "/api/v1/ai-security/settings", headers=owner, json={"show_monitoring_notice": False}
    )
    assert changed.json()["show_monitoring_notice"] is False
    hidden = {"show": False, "event_retention_days": None}
    assert (await cov_client.get(url, headers=member)).json() == hidden
    await cov_client.put("/api/v1/ai-security/settings", headers=owner, json={})
    monkeypatch.setattr(settings, "feature_enable_ai_security_monitoring", False)
    assert (await cov_client.get(url, headers=member)).json() == hidden
    assert (await cov_client.get(url)).status_code == 401


async def test_the_issue_list_filters_by_who_acted(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    _, owner = await seed_user(db_session, org, OrganizationRole.owner)
    now = datetime.now(UTC)
    for source in ("assistant", "mcp"):
        db_session.add(
            AiSecurityIssue(
                organization_id=org.id,
                policy_version=1,
                detector="broad_sharing",
                threat_type="broad_sharing",
                severity="high",
                correlation_key=source,
                source=source,
                title="Title",
                first_seen_at=now,
                last_seen_at=now,
            )
        )
    await db_session.commit()
    found = await cov_client.get(
        "/api/v1/ai-security/issues", headers=owner, params={"source": "mcp"}
    )
    assert [item["source"] for item in found.json()["items"]] == ["mcp"]


def test_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    async def one() -> int:
        return 1

    async def result() -> dict[str, int]:
        return {"counted": 1}

    monkeypatch.setattr(ai_security_tasks, "mark_quiet_organizations", one)
    monkeypatch.setattr(ai_security_tasks, "recount", result)
    assert ai_security_tasks.mark_quiet_days.run() == 1
    assert ai_security_tasks.recount_stats.run() == {"counted": 1}


def test_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    migration = load_migration("20261220_0009_ai_security_daily_stats")
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(sa.text("CREATE TABLE organizations (id CHAR(32) PRIMARY KEY)"))
        connection.execute(sa.text("CREATE TABLE org_ai_security_settings (id CHAR(32))"))
        connection.execute(
            sa.text(
                "CREATE TABLE ai_security_issues (id INTEGER, organization_id CHAR(32), "
                "agent_run_id CHAR(32), created_at TIMESTAMP)"
            )
        )
        connection.execute(
            sa.text("INSERT INTO ai_security_issues (id, agent_run_id) VALUES (1, 'r'), (2, NULL)")
        )
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(connection)))
        migration.upgrade()
        inspector, table = sa.inspect(connection), AiSecurityDailyStat.__table__
        columns = {item["name"] for item in inspector.get_columns(table.name)}
        assert columns == set(table.columns.keys())
        sources = connection.execute(sa.text("SELECT source FROM ai_security_issues ORDER BY id"))
        assert sources.scalars().all() == ["agent", "assistant"]
        migration.downgrade()
        assert table.name not in sa.inspect(connection).get_table_names()
    recorder = FakePostgresOp()
    monkeypatch.setattr(migration, "op", recorder)
    migration.upgrade()
    executed = "\n".join(recorder.statements)
    assert "ai_security_daily_stats ENABLE ROW LEVEL SECURITY" in executed
    assert "ck_ai_security_issues_source_allowed" in executed
    migration.downgrade()
    assert "lock_timeout" in recorder.statements[-1]
