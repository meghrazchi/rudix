"""Rescans, findings over time, and the over-shared flag (1.9.0, R19-06)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import data_scan, gate, rescan, retention
from app.application.ai_security.rescan import RUN_TASK, run_batch, start_run, without_overlap
from app.core.config import settings
from app.domains.ai_security.content.engine import Detection
from app.domains.ai_security.content.scan_policy import PolicySpec, ScanPlan, decide
from app.domains.ai_security.errors import ConflictError
from app.domains.ai_security.services.over_sharing import over_shared_documents
from app.models.ai_content import (
    ConfidenceBand,
    ContentDetectorKind,
    ContentFinding,
    DataScanRun,
    RescanStatus,
    RescanTrigger,
    ScanAction,
)
from app.models.answer_share import AnswerShare
from app.models.bot import BotInstallation
from app.models.chat_share import ChatShare
from app.models.document import Document
from app.models.outbox import OutboxMessage
from tests.ai_content_support import SSN, SSN_TEXT
from tests.ai_scan_support import (  # noqa: F401  (fixture)
    add_chunks,
    findings_of,
    fresh_document,
    make_detector,
    make_policy,
    scan_on,
)
from tests.ai_security_support import (
    factory_of,
    make_chat,
    make_collection,
    make_document,
    make_org,
)


@pytest.fixture(autouse=True)
def _flag(scan_on: None) -> Iterator[None]:  # noqa: F811
    yield


@pytest.fixture(autouse=True)
def _small_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "ai_security_rescan_batch_size", 2)


async def _organization(session: AsyncSession, documents: int = 0) -> tuple[Any, Any, list[UUID]]:
    org, user = await make_org(session)
    ids = []
    for _ in range(documents):
        document = await make_document(session, org, user)
        await add_chunks(session, document, ["Nothing here.", SSN_TEXT])
        ids.append(document.id)
    await session.commit()
    return org, user, sorted(ids)


async def _start(session: AsyncSession, org_id: UUID, **values: Any) -> DataScanRun:
    fields = {"user_id": None, "trigger": RescanTrigger.manual, "key": f"key-{uuid4()}", **values}
    run = await start_run(session, organization_id=org_id, **fields)
    await session.commit()
    return run


async def _finish(session: AsyncSession, run: DataScanRun) -> int:
    batches = 1
    while await run_batch(run.organization_id, run.id, session_factory=factory_of(session)):
        batches += 1
    await session.refresh(run)
    return batches


# --- a run ------------------------------------------------------------------------------


async def test_a_run_scans_every_document_in_batches(db_session: AsyncSession) -> None:
    org, _, ids = await _organization(db_session, 5)
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
    run = await _start(db_session, org.id)
    assert await _finish(db_session, run) == 3
    assert (run.status, run.documents_total, run.documents_scanned) == ("completed", 5, 5)
    assert run.finished_at is not None and run.documents_failed == 0
    for item in ids:
        (finding,) = await findings_of(db_session, item)
        assert finding.match_count == 3
        assert finding.locations == [{"page": 2, "chunk_index": 1, "count": 3}]
        assert SSN not in str(finding.locations)
    queued = await db_session.scalars(
        select(OutboxMessage).where(OutboxMessage.task_name == RUN_TASK)
    )
    assert [row.kwargs["run_id"] for row in queued] == [str(run.id)]
    # A redelivered task of a finished run does nothing.
    assert not await run_batch(org.id, run.id, session_factory=factory_of(db_session))
    assert not await run_batch(org.id, uuid4(), session_factory=factory_of(db_session))


async def test_a_killed_worker_loses_one_document_and_the_sweep_goes_on(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, ids = await _organization(db_session, 4)
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
    run = await _start(db_session, org.id)
    work, seen = rescan.rescan_document, []

    async def killed(organization_id: UUID, document_id: UUID, **values: Any) -> bool:
        seen.append(document_id)
        if len(seen) == 2:
            raise KeyboardInterrupt
        return await work(organization_id, document_id, **values)

    monkeypatch.setattr(rescan, "rescan_document", killed)
    with pytest.raises(KeyboardInterrupt):
        await run_batch(org.id, run.id, session_factory=factory_of(db_session))
    await db_session.refresh(run)
    assert (run.cursor_document_id, run.documents_scanned) == (ids[0], 1)

    # The redelivery finds the lease; nothing is due yet.
    assert not await run_batch(org.id, run.id, session_factory=factory_of(db_session))
    sent: list[tuple[UUID, UUID]] = []
    factory = factory_of(db_session)
    assert await rescan.resume_overdue(lambda *a: sent.append(a), session_factory=factory) == 0
    await db_session.execute(
        update(DataScanRun).values(next_batch_at=datetime.now(UTC) - timedelta(hours=1))
    )
    await db_session.commit()
    assert await rescan.resume_overdue(lambda *a: sent.append(a), session_factory=factory) == 1
    assert sent == [(org.id, run.id)]
    await _finish(db_session, run)
    assert (run.status, run.documents_scanned) == ("completed", 4)
    assert seen == [ids[0], ids[1], *ids[1:]]


async def test_a_worker_that_lost_its_lease_stops(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, _ = await _organization(db_session, 2)
    run = await _start(db_session, org.id)

    async def slow(*_: Any, **__: Any) -> bool:
        await db_session.execute(
            update(DataScanRun).values(next_batch_at=datetime.now(UTC) + timedelta(hours=9))
        )
        await db_session.commit()
        return True

    monkeypatch.setattr(rescan, "rescan_document", slow)
    assert not await run_batch(org.id, run.id, session_factory=factory_of(db_session))
    await db_session.refresh(run)
    assert (run.status, run.documents_scanned) == ("running", 0)


async def test_a_failing_document_is_counted_and_passed_over(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, _ = await _organization(db_session, 1)
    run = await _start(db_session, org.id)
    monkeypatch.setattr(rescan, "rescan_document", AsyncMock(side_effect=RuntimeError(SSN)))
    await _finish(db_session, run)
    assert (run.status, run.documents_scanned, run.documents_failed) == ("completed", 1, 1)


async def test_a_change_during_a_run_starts_it_again(db_session: AsyncSession) -> None:
    org, _, _ = await _organization(db_session, 3)
    run = await _start(db_session, org.id)
    with pytest.raises(ConflictError):
        await _start(db_session, org.id)
    assert (await _start(db_session, org.id, key=run.idempotency_key)).id == run.id
    changed = await _start(db_session, org.id, trigger=RescanTrigger.policy_changed, key=None)
    assert changed.id == run.id and changed.restart_requested
    assert await _finish(db_session, run) == 4
    assert (run.status, run.documents_scanned, run.restart_requested) == ("completed", 3, False)


async def test_the_flag_off_ends_a_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, ids = await _organization(db_session, 1)
    run = await _start(db_session, org.id)
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", False)
    gate.forget_all()
    assert await _finish(db_session, run) == 1
    assert run.status == RescanStatus.failed.value
    assert (await fresh_document(db_session, ids[0])).data_scanned_at is None


async def test_a_run_deleted_on_the_way_is_not_an_error(db_session: AsyncSession) -> None:
    assert not await rescan._end_batch(factory_of(db_session), uuid4(), more=False)


# --- one document over time -------------------------------------------------------------


async def test_findings_follow_the_text_and_the_review(db_session: AsyncSession) -> None:
    org, user, ids = await _organization(db_session, 1)
    policy = await make_policy(
        db_session, org.id, [await make_detector(db_session, org.id)], "restrict_from_ai"
    )
    await db_session.commit()
    factory = factory_of(db_session)

    async def scan_again() -> tuple[bool, ContentFinding]:
        assert await rescan.rescan_document(org.id, ids[0], session_factory=factory)
        document = await fresh_document(db_session, ids[0])
        return document.restricted_from_ai, (await findings_of(db_session, ids[0]))[0]

    restricted, finding = await scan_again()
    assert restricted and finding.status == "open" and finding.over_shared
    first_seen = finding.first_seen_at

    finding.status, finding.reviewed_by_id = "accepted", user.id
    await db_session.commit()
    restricted, finding = await scan_again()
    assert (restricted, finding.status) == (False, "accepted")
    assert finding.first_seen_at == first_seen, "the same row"

    document = await fresh_document(db_session, ids[0])
    await add_chunks(db_session, document, ["Another 456-78-9012."], index_version="v2")
    await db_session.commit()
    # One match in the new version is fewer than accepted: still accepted.
    await db_session.execute(
        update(Document).where(Document.id == ids[0]).values(restricted_from_ai=False)
    )
    finding.match_count = 0
    await db_session.commit()
    restricted, finding = await scan_again()
    assert (restricted, finding.status, finding.reviewed_by_id) == (True, "open", None)

    await add_chunks(db_session, document, ["All clean now."], index_version="v3")
    await db_session.commit()
    restricted, finding = await scan_again()
    assert (restricted, finding.status, finding.match_count) == (False, "remediated", 0)

    policy.enabled, document.restricted_from_ai = False, True
    await db_session.commit()
    restricted, _ = await scan_again()
    assert not restricted, "no policy covers it any more"


async def test_a_rescan_never_quarantines_a_document_in_use(db_session: AsyncSession) -> None:
    org, _, ids = await _organization(db_session, 1)
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "quarantine")
    await db_session.commit()
    assert await rescan.rescan_document(org.id, ids[0], session_factory=factory_of(db_session))
    document = await fresh_document(db_session, ids[0])
    assert (document.status, document.restricted_from_ai) == ("indexed", True)
    assert document.dlp_scan_result["action"] == "warn"


@pytest.mark.isolation
async def test_another_organization_cannot_scan_a_document(db_session: AsyncSession) -> None:
    _, _, ids = await _organization(db_session, 1)
    other, _, _ = await _organization(db_session)
    await make_policy(db_session, other.id, [await make_detector(db_session, other.id)], "warn")
    await db_session.commit()
    factory = factory_of(db_session)
    assert not await rescan.rescan_document(other.id, ids[0], session_factory=factory)
    assert (await fresh_document(db_session, ids[0])).data_scanned_at is None
    assert await findings_of(db_session, ids[0]) == []


async def test_a_policy_without_an_enabled_detector_does_not_count(
    db_session: AsyncSession,
) -> None:
    org, _, ids = await _organization(db_session, 1)
    off = await make_detector(db_session, org.id, enabled=False)
    await make_policy(db_session, org.id, [off], "warn")
    assert await data_scan.load_document_plan(db_session, org.id, ids[0]) is None


async def test_sharing_a_term_between_chunks_counts_once(db_session: AsyncSession) -> None:
    assert without_overlap("one two three", "two three four") == " four"
    assert without_overlap("", "text") == "text"
    assert without_overlap("abc", "xyz") == "xyz"
    assert without_overlap("x" * 9000, "x" * 4000 + "y") == "y"
    org, user = await make_org(db_session)
    document = await make_document(db_session, org, user)
    await add_chunks(db_session, document, [f"Start {SSN}.", f"{SSN}.", f"{SSN}. End"])
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
    await db_session.commit()
    await rescan.rescan_document(org.id, document.id, session_factory=factory_of(db_session))
    assert [item.match_count for item in await findings_of(db_session, document.id)] == [1]


def _found(detector_id: UUID, **values: Any) -> Detection:
    fields = {
        "kind": ContentDetectorKind.builtin_pii,
        "version": 1,
        "count": 0,
        "band": ConfidenceBand.high,
        "locations": (),
        "error": None,
        **values,
    }
    return Detection(detector_id=detector_id, **fields)


def test_the_most_severe_policy_wins_and_an_open_question_is_strict() -> None:
    one, two = uuid4(), uuid4()

    def policy(action: ScanAction, *detectors: UUID, **values: Any) -> PolicySpec:
        fields = {"min_findings": 1, "min_confidence": ConfidenceBand.medium, **values}
        return PolicySpec(id=uuid4(), action=action, detector_ids=frozenset(detectors), **fields)

    warn, block = policy(ScanAction.warn, one), policy(ScanAction.quarantine, two)
    plan = ScanPlan((warn, block), ())
    both = decide(plan, [_found(one, count=1), _found(two, count=1)], {})
    assert both.blocks and both.policy_ids == (block.id, warn.id)
    unsure = decide(plan, [_found(one, count=1), _found(two, error="timeout")], {})
    assert unsure.restricts and unsure.incomplete
    harmless = decide(plan, [_found(one, error="timeout"), _found(two)], {})
    assert harmless.action is ScanAction.allow and harmless.incomplete
    strict = ScanPlan((policy(ScanAction.warn, one, min_confidence=ConfidenceBand.high),), ())
    medium = [_found(one, count=9, band=ConfidenceBand.medium)]
    assert decide(strict, medium, {}).action is ScanAction.allow


# --- over-shared ------------------------------------------------------------------------


async def test_what_makes_a_document_over_shared(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    docs = {
        name: await make_document(db_session, org, user)
        for name in ("loose", "open", "closed", "answer", "chat", "channel", "expired")
    }
    team = [docs[name] for name in docs if name not in ("loose", "open")]
    await make_collection(db_session, org, user, [docs["open"]], access_policy="org_wide")
    await make_collection(db_session, org, user, team, access_policy="admin_only")
    in_channel = await make_collection(
        db_session, org, user, [docs["channel"]], access_policy="admin_only"
    )
    now = datetime.now(UTC)
    for name, model, expires in (
        ("answer", AnswerShare, None),
        ("chat", ChatShare, now + timedelta(days=1)),
        ("expired", AnswerShare, now - timedelta(days=1)),
    ):
        chat, message = await make_chat(db_session, org, user, [docs[name]])
        target = (
            {"chat_session_id": chat.id}
            if model is ChatShare
            else {"chat_message_id": message.id, "access_mode": "org_only"}
        )
        db_session.add(
            model(
                organization_id=org.id,
                shared_by_user_id=user.id,
                token=uuid4().hex,
                expires_at=expires,
                **target,
            )
        )
    db_session.add(
        BotInstallation(
            organization_id=org.id,
            provider="slack",
            external_workspace_id="T1",
            config_json={
                "channel_scopes": [{"channel_id": "C1", "collection_ids": [str(in_channel.id)]}]
            },
        )
    )
    await db_session.commit()
    ids = {document.id: name for name, document in docs.items()}
    found = await over_shared_documents(db_session, organization_id=org.id, document_ids=ids)
    assert {ids[item] for item in found} == {"loose", "open", "answer", "chat", "channel"}
    other, _ = await make_org(db_session)
    assert not await over_shared_documents(db_session, organization_id=other.id, document_ids=ids)
    assert not await over_shared_documents(db_session, organization_id=org.id, document_ids=[])


async def test_the_sweep_follows_changed_access(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    factory = factory_of(db_session)
    assert (await rescan.refresh_over_shared(session_factory=factory))["documents"] == 0
    orgs = []
    for _ in range(3):
        org, user, ids = await _organization(db_session, 2)
        await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
        await db_session.commit()
        for item in ids:
            await rescan.rescan_document(org.id, item, session_factory=factory)
        orgs.append((org, user, ids))
    unchanged = await rescan.refresh_over_shared(session_factory=factory)
    assert unchanged == {"documents": 6, "changed": 0}

    org, user, ids = orgs[1]
    closed = await fresh_document(db_session, ids[0])
    await make_collection(db_session, org, user, [closed], access_policy="admin_only")
    await db_session.commit()
    monkeypatch.setattr(rescan, "_SWEEP_PAGE", 1)
    first = max(orgs, key=lambda item: item[0].id)[0].id
    changed = await rescan.refresh_over_shared(session_factory=factory, start=first)
    assert changed == {"documents": 6, "changed": 1}
    (finding,) = await findings_of(db_session, ids[0])
    assert not finding.over_shared

    monkeypatch.setattr(settings, "ai_security_over_shared_max_documents", 1)
    capped = await rescan.refresh_over_shared(session_factory=factory)
    assert capped["documents"] == 1


# --- retention, tasks -------------------------------------------------------------------


async def test_old_findings_are_deleted(db_session: AsyncSession) -> None:
    from app.models.ai_activity import AiSecurityEngineState

    org, _, ids = await _organization(db_session, 2)
    db_session.add(AiSecurityEngineState(organization_id=org.id))
    await make_policy(db_session, org.id, [await make_detector(db_session, org.id)], "warn")
    await db_session.commit()
    factory = factory_of(db_session)
    for item in ids:
        await rescan.rescan_document(org.id, item, session_factory=factory)
    await db_session.execute(
        update(ContentFinding)
        .where(ContentFinding.document_id == ids[0])
        .values(last_seen_at=datetime.now(UTC) - timedelta(days=366))
    )
    await db_session.commit()
    result = await retention.purge_expired(session_factory=factory)
    assert result["findings"] == 1
    left = [len(await findings_of(db_session, item)) for item in ids]
    assert left == [0, 1]


def test_the_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import data_scan_tasks as tasks
    from app.workers.celery_app import celery_app

    org, target = uuid4(), uuid4()
    sent = []
    monkeypatch.setattr(tasks.run_rescan, "apply_async", lambda **values: sent.append(values))
    batch = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(tasks, "run_batch", batch)
    kwargs = {"organization_id": str(org), "run_id": str(target)}
    assert tasks.run_rescan.run(**kwargs) and not tasks.run_rescan.run(**kwargs)
    assert sent == [{"kwargs": kwargs, "countdown": settings.ai_security_rescan_pause_seconds}]
    batch.assert_awaited_with(org, target)

    async def due(send: Any) -> int:
        send(org, target)
        return 1

    monkeypatch.setattr(tasks, "resume_overdue", due)
    assert tasks.resume_rescans.run() == 1 and sent[1] == {"kwargs": kwargs, "countdown": 0}
    monkeypatch.setattr(tasks, "rescan_document", AsyncMock(return_value=True))
    assert tasks.rescan_one.run(organization_id=str(org), document_id=str(target))
    monkeypatch.setattr(tasks, "refresh_over_shared", AsyncMock(return_value={"documents": 0}))
    assert tasks.refresh_over_shared_flags.run() == {"documents": 0}
    routes = celery_app.conf.task_routes
    for task in (
        tasks.run_rescan,
        tasks.rescan_one,
        tasks.resume_rescans,
        tasks.refresh_over_shared_flags,
    ):
        # Never a queue that documents are ingested on.
        assert routes[task.name]["queue"] == settings.celery_task_default_queue


@pytest.mark.parametrize("still_there", [True, False])
async def test_two_starts_at_the_same_moment(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, still_there: bool
) -> None:
    org, _, _ = await _organization(db_session)
    run = await _start(db_session, org.id)
    seen = AsyncMock(side_effect=[None, run if still_there else None])
    monkeypatch.setattr(rescan._runs, "active", seen)
    if not still_there:
        with pytest.raises(ConflictError):
            await _start(db_session, org.id, trigger=RescanTrigger.policy_changed)
        return
    joined = await _start(db_session, org.id, trigger=RescanTrigger.policy_changed)
    assert joined.id == run.id and joined.restart_requested


async def test_an_unfinished_check_keeps_the_earlier_finding(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, _, ids = await _organization(db_session, 1)
    detector = await make_detector(db_session, org.id)
    await make_policy(db_session, org.id, [detector], "warn")
    await db_session.commit()
    factory = factory_of(db_session)
    await rescan.rescan_document(org.id, ids[0], session_factory=factory)
    monkeypatch.setattr(
        data_scan, "detect", AsyncMock(return_value=[_found(detector.id, error="timeout")])
    )
    await rescan.rescan_document(org.id, ids[0], session_factory=factory)
    (finding,) = await findings_of(db_session, ids[0])
    assert (finding.status, finding.match_count) == ("open", 3)


async def test_without_the_flag_an_ingestion_queues_nothing(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_data_scan_policies_v2", False)
    org, _ = await make_org(db_session)
    assert not await rescan.queue_if_policies_changed(
        db_session, organization_id=org.id, document_id=uuid4(), since=datetime.now(UTC)
    )
