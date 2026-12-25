"""Data scan policies in the ingestion DLP stage and the connector bridge (1.9.0, R19-06)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    IngestionEnv,
    Seeded,
    assert_matches_golden,
    ingestion_env,  # noqa: F401  (fixture)
    snapshot,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_ingestion_golden import PII_TEXT, SCENARIOS, _run_process

from app.application.ai_security import data_scan, gate
from app.application.ai_security.rescan import DOCUMENT_TASK
from app.core.config import settings
from app.domains.connectors.services import ingestion_bridge
from app.models.ai_content import ContentDetector, ContentFinding, DataScanPolicy
from app.models.document import Document
from app.models.outbox import OutboxMessage
from app.models.usage import AuditLog
from tests.ai_content_support import fake_models, topic_config
from tests.ai_scan_support import (  # noqa: F401  (fixture)
    findings_of,
    fresh_document,
    make_detector,
    make_policy,
    scan_on,
)
from tests.ai_security_support import make_collection, make_document, make_org, make_source

PII_COUNT = 5
Env = IngestionEnv


def _db[T](env: Env, work: Callable[[AsyncSession], Any]) -> Any:
    async def run() -> Any:
        async with env.factory() as session:
            result = await work(session)
            await session.commit()
            return result

    return env.run_async(run())


def _policy(env: Env, seeded: Seeded, action: str, kind: str = "builtin_pii", **values: Any) -> Any:
    config = values.pop("config", {})

    async def work(session: AsyncSession) -> Any:
        detector = await make_detector(session, seeded.organization_id, kind, config=config)
        policy = await make_policy(session, seeded.organization_id, [detector], action, **values)
        # Older than the upload: nothing changed while the document was processed.
        old = datetime.now(UTC) - timedelta(days=1)
        for row in (detector, policy):
            await session.execute(
                update(type(row)).where(type(row).id == row.id).values(updated_at=old)
            )
        return detector.id

    return _db(env, work)


def _state(env: Env, seeded: Seeded) -> tuple[Any, list[Any]]:
    async def work(session: AsyncSession) -> Any:
        return (
            await fresh_document(session, seeded.document_id),
            await findings_of(session, seeded.document_id),
        )

    return _db(env, work)


@pytest.mark.parametrize("name", ["dlp_warn", "dlp_quarantine", "upload_text"])
def test_without_a_policy_everything_stays_as_recorded(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
    name: str,
) -> None:
    """The golden snapshots hold rows, pipeline events, and Qdrant payloads of 1.8.0."""
    assert name in SCENARIOS, sorted(SCENARIOS)
    seeded, outcome = SCENARIOS[name](ingestion_env)
    assert_matches_golden(name, snapshot(ingestion_env, seeded, outcome=outcome))
    document, findings = _state(ingestion_env, seeded)
    assert (document.data_scanned_at, document.restricted_from_ai, findings) == (None, False, [])


@pytest.mark.parametrize(
    ("action", "status", "restricted", "recorded"),
    [
        ("allow", "indexed", False, "allow"),
        ("warn", "indexed", False, "warn"),
        ("restrict_from_ai", "indexed", True, "warn"),
        # Chunks of an earlier version may still be served, so a block restricts as well.
        ("quarantine", "quarantined", True, "quarantine"),
        ("reject", "blocked", True, "reject"),
    ],
)
@pytest.mark.parametrize("global_dlp", [True, False])
def test_each_action_of_a_policy(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
    action: str,
    status: str,
    restricted: bool,
    recorded: str,
    global_dlp: bool,
) -> None:
    env = ingestion_env
    env.monkeypatch.setattr(settings, "dlp_enabled", global_dlp)
    env.monkeypatch.setattr(settings, "dlp_action", "warn")
    env.set_content(PII_TEXT.encode())
    seeded = env.seed()
    _policy(env, seeded, action)
    outcome = _run_process(env, seeded, "task-policy")
    document, findings = _state(env, seeded)
    assert document.status == status, outcome
    assert document.restricted_from_ai is restricted
    if global_dlp and recorded == "allow":
        recorded = "warn"  # the installation's rule is the stricter one
    assert document.dlp_scan_result["action"] == recorded
    assert document.dlp_scan_result["total_findings"] == PII_COUNT, "counted once"
    assert document.data_scanned_at is not None
    (finding,) = findings
    assert (finding.match_count, finding.status) == (PII_COUNT, "open")
    assert "123-45" not in str([finding.locations, document.dlp_scan_result, outcome])
    audits = _db(
        env,
        lambda session: session.scalars(
            select(AuditLog.action).where(AuditLog.organization_id == seeded.organization_id)
        ),
    )
    assert ("ai_security.document.restricted" in set(audits)) is restricted


def test_a_policy_below_its_minimum_or_for_other_places_does_nothing(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
) -> None:
    env = ingestion_env
    env.monkeypatch.setattr(settings, "dlp_enabled", False)
    env.set_content(PII_TEXT.encode())
    below = env.seed()
    _policy(env, below, "quarantine", min_findings=PII_COUNT + 1)
    _run_process(env, below, "task-below")
    document, findings = _state(env, below)
    assert (document.status, document.dlp_scan_result["action"]) == ("indexed", "allow")
    assert [item.match_count for item in findings] == [PII_COUNT]

    elsewhere = env.seed()
    _policy(env, elsewhere, "quarantine", scope="collections", collection_ids=[str(uuid4())])
    _run_process(env, elsewhere, "task-elsewhere")
    document, findings = _state(env, elsewhere)
    assert (document.status, document.dlp_scan_result, findings) == ("indexed", None, [])


def test_an_unfinished_topic_check_keeps_the_document_from_the_assistant(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
) -> None:
    env = ingestion_env
    vectors, _ = fake_models(env.monkeypatch)
    vectors.error = RuntimeError("provider down")
    env.set_content(b"The layoffs affect two hundred roles in operations next March.")
    seeded = env.seed()
    _policy(env, seeded, "quarantine", "topic", config=topic_config())
    _run_process(env, seeded, "task-topic")
    document, findings = _state(env, seeded)
    assert (document.status, document.restricted_from_ai, findings) == ("indexed", True, [])


@pytest.mark.parametrize(
    ("installation", "policy", "status", "recorded"),
    [
        ("quarantine", "allow", "quarantined", "quarantine"),
        ("quarantine", "restrict_from_ai", "quarantined", "quarantine"),
        ("quarantine", "reject", "blocked", "reject"),
        ("reject", "quarantine", "blocked", "reject"),
        ("warn", "quarantine", "quarantined", "quarantine"),
    ],
)
def test_the_stricter_of_the_installation_and_the_policy_wins(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
    installation: str,
    policy: str,
    status: str,
    recorded: str,
) -> None:
    env = ingestion_env
    env.monkeypatch.setattr(settings, "dlp_enabled", True)
    env.monkeypatch.setattr(settings, "dlp_action", installation)
    env.set_content(PII_TEXT.encode())
    seeded = env.seed()
    _policy(env, seeded, policy)
    _run_process(env, seeded, "task-stricter")
    document, _ = _state(env, seeded)
    assert (document.status, document.dlp_scan_result["action"]) == (status, recorded)
    assert document.restricted_from_ai


def _restricted_when_indexing(env: Env, seeded: Seeded, content: bytes, task: str) -> list[bool]:
    """Ingest ``content``; whether the document was restricted while the old chunks served."""
    env.set_content(content)
    seen: list[bool] = []

    async def look(_: int) -> None:
        async with env.factory() as session:
            document = await fresh_document(session, seeded.document_id)
            seen.append(document.restricted_from_ai)

    env.fakes.embeddings.before_call = look
    _run_process(env, seeded, task)
    env.fakes.embeddings.before_call = None
    return seen


def test_a_restriction_ends_only_when_the_new_text_is_indexed(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
) -> None:
    env = ingestion_env
    seeded = env.seed()
    _policy(env, seeded, "restrict_from_ai")
    _restricted_when_indexing(env, seeded, PII_TEXT.encode(), "task-first")
    assert _state(env, seeded)[0].restricted_from_ai

    _reopen(env, seeded)
    clean = b"Nothing to see in this text."
    assert set(_restricted_when_indexing(env, seeded, clean, "task-second")) == {True}
    document, _ = _state(env, seeded)
    assert (document.status, document.restricted_from_ai) == ("indexed", False)


def _reopen(env: Env, seeded: Seeded, **values: Any) -> None:
    _db(
        env,
        lambda session: session.execute(
            update(Document)
            .where(Document.id == seeded.document_id)
            .values(status="uploaded", processing_task_id=None, **values)
        ),
    )


def test_a_policy_changed_during_the_ingestion_scans_the_document_again(
    ingestion_env: Env,  # noqa: F811
    scan_on: None,  # noqa: F811
) -> None:
    env = ingestion_env
    env.set_content(PII_TEXT.encode())
    seeded = env.seed()
    _policy(env, seeded, "warn")
    _run_process(env, seeded, "task-quiet")
    assert _queued(env, seeded) == []

    def during(statement: Any) -> Seeded:
        target = env.seed()
        _policy(env, target, "warn")

        async def change(_: int) -> None:
            env.fakes.embeddings.before_call = None
            async with env.factory() as session:
                await session.execute(statement(target))
                await session.commit()

        env.fakes.embeddings.before_call = change
        _run_process(env, target, f"task-{uuid4()}")
        assert _state(env, target)[0].status == "indexed"
        return target

    for model, values in (
        (DataScanPolicy, {"action": "restrict_from_ai"}),
        (DataScanPolicy, {"enabled": False}),
        (ContentDetector, {"version": 2}),
        (ContentFinding, {"status": "accepted"}),
    ):
        changed = during(
            lambda target, model=model, values=values: (
                update(model)
                .where(model.organization_id == target.organization_id)
                .values(**values)
            )
        )
        assert _queued(env, changed) == [str(changed.document_id)], (model, values)


def _queued(env: Env, seeded: Seeded) -> list[str]:
    rows = _db(
        env,
        lambda session: session.scalars(
            select(OutboxMessage).where(
                OutboxMessage.organization_id == seeded.organization_id,
                OutboxMessage.task_name == DOCUMENT_TASK,
            )
        ),
    )
    return [row.kwargs["document_id"] for row in rows]


# --- the connector bridge ---------------------------------------------------------------


async def _decide(session: AsyncSession, org_id: UUID, item: UUID, text: str, **where: Any) -> Any:
    fields = {"collection_id": None, "document_id": None, **where}
    return await ingestion_bridge._dlp_decision(
        session, organization_id=org_id, external_item_id=item, text=text, **fields
    )


async def test_the_bridge_uses_the_policy_of_the_source(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    scan_on: None,  # noqa: F811
) -> None:
    org, _ = await make_org(db_session)
    source, item = await make_source(db_session, org)
    pii = await make_detector(db_session, org.id)
    topic = await make_detector(db_session, org.id, "topic", config=topic_config())
    # The bridge's own rule blocks this text; a milder policy does not change that.
    assert (await _decide(db_session, org.id, item, PII_TEXT)).action == "quarantine"

    vectors, _ = fake_models(monkeypatch)
    await make_policy(
        db_session,
        org.id,
        [pii, topic],
        "warn",
        scope="connector_sources",
        source_ids=[str(source.id)],
    )
    decided = await _decide(db_session, org.id, item, PII_TEXT)
    assert (decided.action, decided.total_findings) == ("quarantine", PII_COUNT)
    assert vectors.calls == [], "no model call inside the caller's transaction"
    assert (await _decide(db_session, org.id, item, "")).action == "allow"

    other, _ = await make_org(db_session)
    assert (await _decide(db_session, other.id, item, PII_TEXT)).action == "quarantine"


async def test_the_bridge_uses_the_policy_of_the_collection(
    db_session: AsyncSession,
    scan_on: None,  # noqa: F811
) -> None:
    org, user = await make_org(db_session)
    _, item = await make_source(db_session, org)
    document = await make_document(db_session, org, user)
    collection = await make_collection(db_session, org, user, [document])
    pii = await make_detector(db_session, org.id)
    await make_policy(
        db_session,
        org.id,
        [pii],
        "reject",
        scope="collections",
        collection_ids=[str(collection.id)],
    )
    first = await _decide(db_session, org.id, item, PII_TEXT, collection_id=collection.id)
    again = await _decide(db_session, org.id, item, PII_TEXT, document_id=document.id)
    assert (first.action, again.action) == ("reject", "reject")


async def test_the_flag_off_reads_no_policy(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate.forget_all()
    org, _ = await make_org(db_session)
    _, item = await make_source(db_session, org)

    async def forbidden(*_: Any, **__: Any) -> None:
        raise AssertionError("policies were read with the flag off")

    monkeypatch.setattr(data_scan, "load_plan", forbidden)
    assert await _decide(db_session, org.id, item, "text") is not None
    gate.forget_all()
