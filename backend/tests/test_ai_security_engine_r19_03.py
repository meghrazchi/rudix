"""The detection engine (1.9.0, R19-03): exactly once, per organization, one issue per subject."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import detection, dispatch, gate, issue_sink
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.failures import is_data_error, is_transient
from app.core.config import settings
from app.core.metrics import registry as metrics
from app.domains.ai_security.detectors.base import EventFact, Subject
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.models.ai_activity import AiSecurityEngineState
from app.models.ai_security import AiSecurityIssue, AiSecurityIssueEvent, AiSecurityPolicy
from app.models.user import User
from tests.ai_security_support import (
    activity,
    factory_of,
    make_chat,
    make_collection,
    make_document,
    make_label,
    make_org,
)

pytestmark = pytest.mark.both_dialects


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "metrics_enabled", True)
    gate.forget_all()
    yield
    gate.forget_all()


class World:
    """Two customers' documents, a chat session, and helpers that act and process."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def build(self) -> World:
        session = self.session
        self.org, self.user = await make_org(session)
        self.org_id = self.org.id
        self.user_id = self.user.id
        self.acme_doc = await make_document(session, self.org, self.user)
        self.globex_doc = await make_document(session, self.org, self.user)
        acme = await make_collection(session, self.org, self.user, [self.acme_doc])
        globex = await make_collection(session, self.org, self.user, [self.globex_doc])
        await make_label(session, self.org, "acme", collections=[acme])
        await make_label(session, self.org, "globex", collections=[globex])
        self.chat, self.message = await make_chat(session, self.org, self.user, [self.globex_doc])
        await session.commit()
        return self

    async def act(self, kind: str, *documents: Any, **values: Any) -> None:
        fields = {"actor_user_id": self.user_id, "chat_session_id": self.chat.id, **values}
        event = activity(kind=kind, documents=[item.id for item in documents] or None, **fields)
        await enqueue_events(self.session, self.org_id, [event])
        await self.session.commit()

    async def process(self) -> bool:
        factory = factory_of(self.session)
        return await dispatch.process_organization(self.org_id, session_factory=factory)

    async def exposure(self) -> None:
        await self.act("retrieve", self.acme_doc)
        await self.act("retrieve", self.globex_doc)
        await self.act("share", self.globex_doc, destination_type="chat_share")

    async def issues(self) -> list[AiSecurityIssue]:
        stmt = (
            select(AiSecurityIssue)
            .where(AiSecurityIssue.organization_id == self.org_id)
            .order_by(AiSecurityIssue.last_event_sequence, AiSecurityIssue.detector)
            .execution_options(populate_existing=True)
        )
        found = list((await self.session.execute(stmt)).scalars().all())
        await self.session.commit()
        return found

    async def links(self, issue_id: UUID) -> list[int]:
        stmt = (
            select(AiSecurityIssueEvent.event_sequence)
            .where(AiSecurityIssueEvent.issue_id == issue_id)
            .order_by(AiSecurityIssueEvent.event_sequence)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def policy(self, detector: str, **values: Any) -> AiSecurityPolicy:
        rows = await detection.organization_policies(self.session, detection._policies, self.org_id)
        policy = next(row for row in rows if row.detector == detector)
        for name, value in values.items():
            setattr(policy, name, value)
        await self.session.commit()
        return policy

    async def state(self) -> AiSecurityEngineState:
        state = await self.session.get(AiSecurityEngineState, self.org_id, populate_existing=True)
        assert state is not None
        await self.session.commit()
        return state


@pytest.fixture
async def world(db_session: AsyncSession) -> World:
    return await World(db_session).build()


async def test_an_exposure_opens_one_issue_and_repeats_update_it(world: World) -> None:
    await world.exposure()
    assert await world.process() is False
    (issue,) = await world.issues()
    assert (issue.detector, issue.threat_type) == (
        "cross_scope_exposure",
        "sensitive_data_exfiltration",
    )
    assert (issue.status, issue.severity, issue.policy_version) == ("open", "high", 1)
    assert issue.correlation_key == f"session:{world.chat.id}"
    assert issue.title == "Content of 2 scopes combined and sent out"
    assert (issue.event_count, issue.resource_count, issue.out_of_scope_resource_count) == (3, 2, 1)
    assert issue.out_of_scope_resource_ids == [str(world.globex_doc.id)]
    assert issue.actor_user_id == world.user_id and issue.chat_session_id == world.chat.id
    assert await world.links(issue.id) == [1, 2, 3]

    await world.process()  # redelivery
    assert (await world.issues())[0].event_count == 3
    await world.act("share", world.globex_doc, destination_type="chat_share")
    await world.process()
    (again,) = await world.issues()
    assert again.id == issue.id and again.event_count == 4 and again.last_event_sequence == 4
    state = await world.state()
    assert state.processed_sequence == state.last_sequence == 4


async def test_matches_of_one_batch_become_one_update(world: World) -> None:
    await world.exposure()
    await world.act("share", world.globex_doc, destination_type="answer_share")
    await world.process()
    (issue,) = await world.issues()
    assert issue.event_count == 4 and await world.links(issue.id) == [1, 2, 3, 4]


async def test_a_closed_issue_stays_closed_until_new_evidence(world: World) -> None:
    await world.exposure()
    await world.process()
    (issue,) = await world.issues()
    issue.status = "false_positive"
    await world.session.commit()
    await world.act("share", world.globex_doc, destination_type="chat_share")
    await world.process()
    assert len(await world.issues()) == 1  # the earlier reads were judged already
    await world.exposure()
    await world.process()
    issues = await world.issues()
    assert [item.status for item in issues] == ["false_positive", "open"]


async def test_the_severity_rises_unless_a_person_set_it(world: World) -> None:
    await world.policy("broad_sharing", severity="critical", thresholds={"max_audience": 1})
    policy = await world.policy("cross_scope_exposure", severity="low")
    await world.exposure()
    await world.process()
    policy.severity = "medium"
    await world.session.commit()
    await world.act("share", world.globex_doc)
    await world.process()
    (issue,) = await world.issues()
    assert issue.severity == "medium"
    issue.severity, issue.severity_is_manual = "low", True
    await world.session.commit()
    await world.act("share", world.globex_doc)
    await world.process()
    assert (await world.issues())[0].severity == "low"


async def test_a_public_link_to_sensitive_content_is_critical(world: World) -> None:
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.act("share", world.acme_doc, audience_kind="public")
    await world.process()
    (issue,) = await world.issues()
    assert (issue.detector, issue.severity) == ("broad_sharing", "critical")


async def test_actor_policies_span_sessions_and_fall_back(world: World) -> None:
    await world.policy("mass_destructive_writes", thresholds={"max_operations": 2})
    delete = {"tool_name": "documents.delete", "surface": "api"}
    for _ in range(3):
        await world.act("tool_delete", chat_session_id=None, agent_run_id=uuid4(), **delete)
    await world.process()
    (issue,) = await world.issues()
    assert issue.correlation_key == f"actor:{world.user_id}" and issue.event_count == 3


async def test_only_enabled_policies_that_target_the_event_run(world: World) -> None:
    await world.policy("cross_scope_exposure", applies_to="agents")
    await world.exposure()
    await world.process()
    assert await world.issues() == []
    await world.policy("cross_scope_exposure", applies_to="assistant", enabled=False)
    await world.exposure()
    await world.process()
    assert await world.issues() == []
    for detector in ("mass_destructive_writes", "data_harvesting", "broad_sharing"):
        await world.policy(detector, enabled=False)
    await world.exposure()
    await world.process()
    assert (await world.state()).processed_sequence == 9


async def test_a_failing_detector_does_not_stop_the_others(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError("bug")

    policy = await world.policy("cross_scope_exposure")
    detector = detection.registry.get(policy.detector)
    monkeypatch.setattr(type(detector), "evaluate", broken)
    world.globex_doc.dlp_scan_result = {"total_findings": 1}
    await world.act("retrieve", world.acme_doc)
    await world.act("share", world.globex_doc, audience_kind="public")
    name, labels = "rudix_ai_security_detector_errors_total", {"detector": policy.detector}
    before = metrics.get_sample_value(name, labels) or 0
    await world.process()
    assert [issue.detector for issue in await world.issues()] == ["broad_sharing"]
    assert metrics.get_sample_value(name, labels) == before + 1


async def test_an_issue_outlives_the_account_of_its_actor(world: World) -> None:
    """Exfiltrate, then delete the own account before the evaluation runs."""
    insider = User(
        organization_id=world.org_id,
        external_auth_id=f"insider-{uuid4().hex}",
        email=f"insider-{uuid4().hex[:8]}@example.com",
        display_name="Insider",
    )
    world.session.add(insider)
    await world.session.commit()
    world.user_id = insider.id
    await world.exposure()
    await world.session.execute(delete(User).where(User.id == insider.id))
    await world.session.commit()
    await world.act("retrieve", actor_user_id=None, chat_session_id=None)
    assert await world.process() is False
    (issue,) = await world.issues()
    assert issue.actor_user_id is None and issue.event_count == 3
    state = await world.state()
    assert state.processed_sequence == state.last_sequence == 4


async def test_an_issue_that_cannot_be_written_is_skipped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = issue_sink._record

    async def refuse(session: AsyncSession, organization_id: UUID, item: Any) -> Any:
        if item.detector.key == "cross_scope_exposure":
            await session.execute(text("SELECT * FROM no_such_table"))
        return await original(session, organization_id, item)

    async def silent(*_: Any, **__: Any) -> None:
        raise RuntimeError("no mail today")

    monkeypatch.setattr(issue_sink, "_record", refuse)
    monkeypatch.setattr(issue_sink, "announce_issue", silent)
    world.globex_doc.dlp_scan_result = {"total_findings": 1}
    await world.act("retrieve", world.acme_doc)
    await world.act("share", world.globex_doc, audience_kind="public")
    name = "rudix_ai_security_issue_errors_total"
    steps = [
        {"detector": "cross_scope_exposure", "step": "write"},
        {"detector": "broad_sharing", "step": "announce"},
    ]
    before = [metrics.get_sample_value(name, step) or 0 for step in steps]
    await world.process()
    assert [issue.detector for issue in await world.issues()] == ["broad_sharing"]
    assert [metrics.get_sample_value(name, step) for step in steps] == [n + 1 for n in before]
    assert (await world.state()).processed_sequence == 2


async def test_a_lost_connection_is_retried_not_skipped(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def lost(*_: Any, **__: Any) -> None:
        raise ConnectionError("gone")

    await world.exposure()
    for target, name in ((issue_sink, "_record"), (detection, "_detect_subjects")):
        with monkeypatch.context() as patch:
            patch.setattr(target, name, lost)
            with pytest.raises(ConnectionError):
                await world.process()
        assert (await world.state()).processed_sequence == 0
    await world.process()
    assert len(await world.issues()) == 1


async def test_activity_is_stored_while_the_evaluation_fails(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any, **__: Any) -> int:
        raise RuntimeError("policies cannot be read")

    await world.exposure()
    with monkeypatch.context() as patch:
        patch.setattr(dispatch, "evaluate_batch", broken)
        with pytest.raises(RuntimeError, match="policies"):
            await world.process()
    state = await world.state()
    assert (state.last_sequence, state.processed_sequence) == (3, 0)
    await world.process()
    assert len(await world.issues()) == 1


def test_which_errors_are_worth_a_retry() -> None:
    def refused(sqlstate: str, **values: Any) -> DBAPIError:
        cause = type("Refused", (Exception,), {"sqlstate": sqlstate})()
        return DBAPIError("SELECT", {}, cause, **values)

    for sqlstate in ("08006", "40P01", "53300", "57P01", "55P03"):
        assert is_transient(refused(sqlstate)) and not is_data_error(refused(sqlstate))
    assert is_transient(refused("", connection_invalidated=True)) and is_transient(TimeoutError())
    for error in (refused("57014"), refused("42P01"), RuntimeError()):
        assert not is_transient(error) and not is_data_error(error)
    assert is_data_error(refused("22021")) and is_data_error(ValueError())


async def test_evidence_links_are_bounded_but_counted(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ai_security_issue_max_events", 4)
    await world.exposure()
    await world.process()
    for _ in range(2):
        await world.act("share", world.globex_doc, destination_type="chat_share")
        await world.process()
    await world.act("share", world.globex_doc, destination_type="chat_share")
    await world.process()
    (issue,) = await world.issues()
    assert issue.event_count == 6 and len(await world.links(issue.id)) == 4


async def test_work_is_done_in_bounded_batches(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ai_security_evaluate_batch_size", 1)
    monkeypatch.setattr(settings, "ai_security_max_batches_per_run", 2)
    monkeypatch.setattr(detection, "SUBJECTS_PER_QUERY", 1)
    await world.exposure()
    runs = 0
    while await world.process():
        runs += 1
    assert runs >= 2
    (issue,) = await world.issues()
    assert issue.event_count == 3


async def test_events_removed_before_evaluation_do_not_block(world: World) -> None:
    world.session.add(
        AiSecurityEngineState(organization_id=world.org_id, last_sequence=9, processed_sequence=2)
    )
    await world.session.commit()
    await world.process()
    assert (await world.state()).processed_sequence == 9


async def test_a_busy_organization_is_not_evaluated_twice(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def locked(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(ActivityRepository, "lock_state", locked)
    with pytest.raises(detection.OrganizationBusyError):
        await detection.evaluate_batch(world.org_id, session_factory=factory_of(world.session))


@pytest.mark.isolation
async def test_another_organizations_events_and_labels_never_count(world: World) -> None:
    other = await World(world.session).build()
    # The same session id in another organization is not the same session.
    await other.act("retrieve", other.acme_doc, chat_session_id=world.chat.id)
    await other.process()
    await world.act("retrieve", world.globex_doc)
    await world.act("share", world.globex_doc, destination_type="chat_share")
    await world.process()
    assert await world.issues() == [] and await other.issues() == []
    # Labels of another organization resolve to nothing, even when an event names them.
    labels = await detection._reads.scope_types(
        world.session,
        organization_id=other.org_id,
        label_ids=[UUID(int=1), *await _label_ids(world)],
    )
    assert labels == {}


async def _label_ids(world: World) -> list[UUID]:
    from app.models.data_scope import DataScopeLabel

    stmt = select(DataScopeLabel.id).where(DataScopeLabel.organization_id == world.org_id)
    return list((await world.session.execute(stmt)).scalars().all())


# --- pure parts -------------------------------------------------------------------------


def _fact(**values: Any) -> EventFact:
    fields = {"id": uuid4(), "sequence": 1, "occurred_at": datetime.now(UTC), "surface": "web"}
    return EventFact(**{**fields, "kind": "retrieve", **values})


def test_subjects() -> None:
    run, chat, actor = uuid4(), uuid4(), uuid4()
    everything = _fact(agent_run_id=run, chat_session_id=chat, actor_user_id=actor)
    assert detection.subject_of(everything, Subject.interaction) == ("run", run)
    assert detection.subject_of(everything, Subject.actor) == ("actor", actor)
    anonymous = _fact(chat_session_id=chat)
    assert detection.subject_of(anonymous, Subject.actor) == ("session", chat)
    assert detection.subject_of(_fact(actor_user_id=actor), Subject.interaction)[0] == "actor"  # type: ignore[index]
    assert detection.subject_of(_fact(), Subject.actor) is None


async def test_an_event_without_a_subject_stands_alone(world: World) -> None:
    world.acme_doc.dlp_scan_result = {"total_findings": 2}
    await world.act(
        "share", world.acme_doc, audience_kind="public", actor_user_id=None, chat_session_id=None
    )
    await world.process()
    (issue,) = await world.issues()
    assert issue.correlation_key.startswith("event:") and issue.event_count == 1


def test_policy_targets() -> None:
    chat, mcp = _fact(), _fact(surface="mcp")
    assert detection.applies("all", chat) and detection.applies("assistant", chat)
    assert not detection.applies("agents", chat) and detection.applies("agents", mcp)
    assert not detection.applies("assistant", mcp) and not detection.applies("listed", mcp)


async def test_no_foreign_labels_no_lookup() -> None:
    match: Any = SimpleNamespace(foreign_label_ids=frozenset())
    assert await issue_sink._out_of_scope(None, uuid4(), match) == []  # type: ignore[arg-type]


async def test_stored_but_unevaluated_activity_counts_as_lag(world: World) -> None:
    now = datetime.now(UTC)
    world.session.add(
        AiSecurityEngineState(
            organization_id=world.org_id,
            last_sequence=2,
            processed_sequence=1,
            updated_at=now - timedelta(minutes=5),
        )
    )
    await world.session.commit()
    sent: list[UUID] = []
    await dispatch.dispatch_waiting(sent.append, now=now, session_factory=factory_of(world.session))
    assert sent == [world.org_id]
    assert (metrics.get_sample_value("rudix_ai_security_lag_seconds") or 0) >= 299
