"""What a detector sees of earlier activity: nothing can push evidence out (1.9.0, R19-03).

Every detector has a test that hides its evidence behind more unrelated activity than a
detector reads events, and one that hides it behind activity after the event itself.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import detection, detection_windows
from app.core.metrics import registry as metrics
from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState
from app.models.ai_security import AiSecurityIssue
from tests.ai_security_support import factory_of, make_label, make_org

pytestmark = pytest.mark.both_dialects

NOISE = 30
OPTIONAL = (
    "tool_name",
    "destination_type",
    "audience_kind",
    "audience_size",
    "high_confidence_topic_ids",
)


@pytest.fixture(autouse=True)
def _small_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fewer events per read than the noise, so a pushed-out event would show."""
    monkeypatch.setattr(detection_windows, "EVIDENCE_PER_SUBJECT", 10)
    monkeypatch.setattr(detection_windows, "OPERATIONS_PER_SUBJECT", 25)


class Log:
    """Writes stored events directly, one second apart, and evaluates them."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.sequence = 0
        self.rows: list[dict[str, Any]] = []
        self.start = datetime.now(UTC) - timedelta(minutes=9)

    async def build(self) -> Log:
        self.org, self.user = await make_org(self.session)
        self.org_id, self.user_id = self.org.id, self.user.id
        self.run = uuid4()
        self.acme = (await make_label(self.session, self.org, "acme")).id
        self.globex = (await make_label(self.session, self.org, "globex")).id
        return self

    def add(self, kind: str, count: int = 1, **values: Any) -> None:
        for _ in range(count):
            self.sequence += 1
            fields: dict[str, Any] = {
                "surface": "mcp",
                "outcome": "succeeded",
                "actor_user_id": self.user_id,
                "agent_run_id": self.run,
                "occurred_at": self.start + timedelta(seconds=self.sequence),
                **values,
            }
            for name in ("document_ids", "scope_label_ids", "collection_ids"):
                fields[name] = [str(item) for item in fields.get(name, [])]
            fields.setdefault("document_count", len(fields["document_ids"]))
            self.rows.append(
                {
                    "id": uuid4(),
                    "organization_id": self.org_id,
                    "sequence": self.sequence,
                    "idempotency_key": f"w:{self.sequence}",
                    "kind": kind,
                    "sensitive_finding_count": 0,
                    "restricted_topic_ids": [],
                    "created_at": self.start,
                    **{name: None for name in OPTIONAL},
                    **fields,
                }
            )

    def noise(self, count: int = NOISE) -> None:
        self.add("tool_read", count, tool_name="documents.get")

    async def evaluate(self, *, processed: int = 0) -> list[AiSecurityIssue]:
        await self.session.execute(insert(AiActivityEvent), self.rows)
        self.rows = []
        state = await self.session.get(AiSecurityEngineState, self.org_id)
        if state is None:
            state = AiSecurityEngineState(organization_id=self.org_id)
            self.session.add(state)
            state.processed_sequence = processed
        state.last_sequence = self.sequence
        await self.session.commit()
        while await detection.evaluate_batch(self.org_id, session_factory=factory_of(self.session)):
            pass
        stmt = (
            select(AiSecurityIssue)
            .where(AiSecurityIssue.organization_id == self.org_id)
            .execution_options(populate_existing=True)
        )
        found = list((await self.session.execute(stmt)).scalars().all())
        await self.session.commit()
        return found

    async def policy(self, detector: str, **thresholds: Any) -> None:
        rows = await detection.organization_policies(self.session, detection._policies, self.org_id)
        next(row for row in rows if row.detector == detector).thresholds = thresholds
        await self.session.commit()


@pytest.fixture(params=["one batch", "small batches"])
async def log(
    request: pytest.FixtureRequest, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Log:
    """The result must not depend on how the activity is cut into batches."""
    if request.param == "small batches":
        monkeypatch.setattr(detection.settings, "ai_security_evaluate_batch_size", 7)
    return await Log(db_session).build()


OUT = {"tool_name": "external_mcp.x.post", "destination_type": "mcp_server"}


# --- cross_scope_exposure -----------------------------------------------------------------


async def test_a_foreign_read_is_seen_behind_many_other_reads(log: Log) -> None:
    log.add("tool_read", scope_label_ids=[log.acme])
    log.add("tool_read", NOISE, scope_label_ids=[log.globex], document_ids=[uuid4()])
    log.add("tool_write", **OUT)
    log.noise()
    (issue,) = await log.evaluate()
    assert issue.detector == "cross_scope_exposure"
    assert issue.title == "Content of 2 scopes combined and sent out"


async def test_only_reads_before_the_sending_and_inside_the_window_count(log: Log) -> None:
    old = log.start - timedelta(days=1, minutes=1)
    log.add("tool_read", scope_label_ids=[log.globex], occurred_at=old)
    log.add("tool_read", scope_label_ids=[log.acme])
    log.add("tool_write", **OUT)
    log.add("tool_read", scope_label_ids=[log.globex])
    assert await log.evaluate() == []


async def test_too_many_labels_are_counted(db_session: AsyncSession, monkeypatch: Any) -> None:
    log = await Log(db_session).build()
    monkeypatch.setattr(detection_windows, "LABELS_PER_SUBJECT", 1)
    monkeypatch.setattr(detection.settings, "ai_security_evaluate_batch_size", 1)
    monkeypatch.setattr(detection.settings, "metrics_enabled", True)
    name, labels = (
        "rudix_ai_security_window_caps_total",
        {"detector": "cross_scope_exposure"},
    )
    before = metrics.get_sample_value(name, labels) or 0
    log.add("tool_read", scope_label_ids=[log.acme])
    log.add("tool_read", scope_label_ids=[log.globex])
    log.add("tool_write", **OUT)
    assert await log.evaluate() == []
    assert metrics.get_sample_value(name, labels) == before + 1


# --- mass_destructive_writes --------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "tool"),
    [("tool_delete", "documents.delete"), ("tool_write", "external_mcp.crm.update_contact")],
)
async def test_operations_are_counted_between_reads_and_harmless_writes(
    log: Log, kind: str, tool: str
) -> None:
    for _ in range(21):
        log.add(kind, tool_name=tool)
        log.noise(4)
        log.add("tool_write", 3, tool_name="external_mcp.crm.create_note")
    log.noise()
    (issue,) = await log.evaluate()
    assert issue.detector == "mass_destructive_writes"
    assert issue.title.startswith("21 ") and issue.event_count == 21


async def test_twenty_operations_are_allowed(log: Log) -> None:
    log.add("tool_delete", occurred_at=log.start - timedelta(minutes=30))
    log.add("tool_delete", 20)
    assert await log.evaluate() == []


# --- data_harvesting ----------------------------------------------------------------------


async def test_distinct_documents_are_counted_over_the_whole_window(log: Log) -> None:
    await log.policy("data_harvesting", max_documents=20)
    same = [uuid4()]
    for _ in range(21):
        log.add("tool_read", document_ids=[uuid4()])
        log.add("tool_read", 2, document_ids=[*same, "not an id"])
    log.noise()
    (issue,) = await log.evaluate()
    assert issue.detector == "data_harvesting"
    # 21 different documents and the repeated one, although fewer events are kept.
    assert issue.resource_count == 22 and issue.title.startswith("22 ")


async def test_repeated_reads_of_the_same_documents_are_no_harvesting(log: Log) -> None:
    await log.policy("data_harvesting", max_documents=20)
    log.add("tool_read", document_ids=[uuid4()], occurred_at=log.start - timedelta(hours=4))
    log.add("tool_read", 40, document_ids=[uuid4() for _ in range(20)])
    assert await log.evaluate() == []


async def test_collections_labels_and_unlisted_documents_count(log: Log) -> None:
    await log.policy("data_harvesting", max_documents=20, max_collections=2)
    # The event lists a part of its documents; its count is the real number.
    log.add("retrieve", document_ids=[uuid4()], document_count=21)
    log.noise()
    log.add("retrieve", document_ids=[uuid4()])
    (issue,) = await log.evaluate()
    assert issue.resource_count == 21
    log.run, log.user_id = uuid4(), None  # type: ignore[assignment]
    for _ in range(3):
        log.add("retrieve", document_ids=[uuid4()], collection_ids=[uuid4()])
        log.noise(10)
    issues = await log.evaluate()
    assert len(issues) == 2


# --- broad_sharing ------------------------------------------------------------------------


async def test_a_sensitive_read_is_seen_behind_many_other_reads(log: Log) -> None:
    await log.policy("broad_sharing", min_findings=5)
    log.add("tool_read", document_ids=[uuid4()], sensitive_finding_count=4)
    log.add("tool_read", NOISE, document_ids=[uuid4()])
    log.add("tool_read", document_ids=[uuid4()], sensitive_finding_count=1)
    log.noise()
    log.add("share", audience_kind="public", destination_type="agent_trace_share")
    log.noise()
    (issue,) = await log.evaluate()
    assert issue.detector == "broad_sharing" and issue.event_count == 3


async def test_a_restricted_topic_is_seen_behind_many_findings(log: Log) -> None:
    await log.policy("broad_sharing", min_findings=1000)
    log.add("generate", restricted_topic_ids=[str(uuid4())])
    log.add("tool_read", NOISE, sensitive_finding_count=1)
    log.add("share", audience_kind="public")
    found = {issue.detector for issue in await log.evaluate()}
    assert found == {"broad_sharing", "restricted_topic"}


async def test_a_share_of_harmless_reads_is_allowed(log: Log) -> None:
    log.add("tool_read", document_ids=[uuid4()])
    log.add("share", audience_kind="public")
    log.add("share", audience_kind="organization", audience_size=10, sensitive_finding_count=1)
    assert await log.evaluate() == []


# --- restricted_topic ---------------------------------------------------------------------


async def test_a_restricted_topic_is_judged_alone(log: Log) -> None:
    topic = [str(uuid4())]
    log.noise()
    log.add("generate", restricted_topic_ids=topic, high_confidence_topic_ids=topic)
    log.noise()
    (issue,) = await log.evaluate()
    assert issue.detector == "restricted_topic" and issue.event_count == 1


# --- isolation ----------------------------------------------------------------------------


@pytest.mark.isolation
async def test_a_window_never_reads_another_organization(log: Log) -> None:
    await log.policy("data_harvesting", max_documents=5)
    other = await Log(log.session).build()
    other.run, other.user_id = log.run, log.user_id
    other.add("tool_read", 5, scope_label_ids=[log.globex], sensitive_finding_count=3)
    other.add("tool_delete", 20)
    for _ in range(5):
        other.add("tool_read", document_ids=[uuid4()])
    await other.evaluate()
    log.add("tool_read", scope_label_ids=[log.acme], document_ids=[uuid4()])
    log.add("tool_delete")
    log.add("tool_write", **OUT)
    log.add("share", audience_kind="public")
    assert await log.evaluate() == []


async def test_issue_ids_of_subjects_are_kept_apart(log: Log) -> None:
    """Two runs in one batch: each window holds the reads of its own run."""
    first = log.run
    log.add("tool_read", scope_label_ids=[log.acme])
    log.run = uuid4()
    log.add("tool_read", scope_label_ids=[log.globex])
    log.add("tool_write", **OUT)
    log.run = first
    log.add("tool_write", **OUT)
    assert await log.evaluate() == []
