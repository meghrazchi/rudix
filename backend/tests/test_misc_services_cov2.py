"""Small branches across chat, auth, realtime, billing, roles and agents (coverage round 2)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.agents import run_reaper
from app.application.chat.transports import sse
from app.application.realtime import publisher
from app.core.config import settings
from app.domains.auth.services import lockout
from app.domains.billing.services import billing_events as be
from app.domains.chat.services.answer_refiner_service import _RefinerOutput
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.query_rewriting_service import _RewritingOutput
from app.domains.chat.services.trust_metrics_service import (
    TrustMetricsService,
    TrustMetricsSnapshot,
)
from app.domains.realtime.events import Audience, RealtimeEvent
from app.domains.roles.repositories.roles import RolesRepository
from app.models.organization import Organization
from app.models.usage import UsageEvent

# ---------------------------------------------------------------- pydantic validators


def test_refiner_changes_must_be_a_list() -> None:
    assert (
        _RefinerOutput.model_validate({"refined_answer": "a", "changes_made": "x"}).changes_made
        == []
    )


def test_rewriter_sub_queries_must_be_a_list() -> None:
    with pytest.raises(ValueError, match="sub_queries must be a list"):
        _RewritingOutput.model_validate(
            {"strategy": "rewrite", "primary_query": "q", "sub_queries": "not a list"}
        )
    assert (
        _RewritingOutput.model_validate(
            {"strategy": "rewrite", "primary_query": "q", "sub_queries": None}
        ).sub_queries
        == []
    )


def test_aux_usage_total_tokens() -> None:
    usage = AuxCallUsage(provider_key="p", model_name="m", prompt_tokens=7, completion_tokens=5)
    assert usage.total_tokens == 12


# ------------------------------------------------------------------------ lockout


def test_naive_lock_timestamps_are_treated_as_utc() -> None:
    naive_future = (datetime.now(UTC) + timedelta(minutes=5)).replace(tzinfo=None)
    naive_past = (datetime.now(UTC) - timedelta(minutes=5)).replace(tzinfo=None)
    assert lockout.is_account_locked(SimpleNamespace(account_locked_until=None)) is False  # type: ignore[arg-type]
    assert lockout.is_account_locked(SimpleNamespace(account_locked_until=naive_future)) is True  # type: ignore[arg-type]
    assert lockout.is_account_locked(SimpleNamespace(account_locked_until=naive_past)) is False  # type: ignore[arg-type]


# ----------------------------------------------------------------------- realtime


def test_record_realtime_event_ignores_empty_batches_and_disabled_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeSession:
        info: dict[str, Any] = {}  # noqa: RUF012

    session = FakeSession()
    monkeypatch.setattr(settings, "realtime_events_enabled", False)
    monkeypatch.setattr(publisher, "_sync_session", lambda s: s)
    monkeypatch.setattr(publisher, "install_realtime_listeners", lambda: None)
    event = RealtimeEvent.build(
        "documents.changed",
        organization_id=uuid4(),
        payload={},
        audience=Audience.of(all_members=True),
    )
    publisher.record_realtime_event(session, event)  # type: ignore[arg-type]
    assert session.info == {}
    monkeypatch.setattr(settings, "realtime_events_enabled", True)
    publisher.record_realtime_event(session, [])  # type: ignore[arg-type]
    assert session.info == {}
    publisher.record_realtime_event(session, [event, event])  # type: ignore[arg-type]
    assert next(iter(session.info.values())) == [event]


# --------------------------------------------------------------------------- sse


@pytest.mark.asyncio
async def test_sse_frames_send_keepalives_until_the_run_ends(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ws_chat_heartbeat_interval_seconds", 0.01)
    queue: asyncio.Queue[Any] = asyncio.Queue()

    async def finish() -> None:
        await asyncio.sleep(0.05)
        await queue.put(None)

    run = asyncio.create_task(finish())
    frames = [frame async for frame in sse._frames(queue, run)]
    assert frames and set(frames) == {sse.SSE_KEEPALIVE_FRAME}
    await run


# ------------------------------------------------------------------------ reaper


class FakeWorker:
    def __init__(self, leases: list[Any], *, fail_lost: bool, requeue: bool) -> None:
        self.leases = leases
        self._fail_lost = fail_lost
        self._requeue = requeue
        self.requeued: list[Any] = []

    async def list_expired(self, session: Any, **_: Any) -> list[Any]:
        return self.leases

    async def fail_lost(self, session: Any, **_: Any) -> bool:
        return self._fail_lost

    async def requeue_expired(self, session: Any, **kwargs: Any) -> bool:
        self.requeued.append(kwargs["run_id"])
        return self._requeue


@pytest.mark.asyncio
async def test_reaper_skips_runs_that_changed_underneath_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def factory() -> Any:
        yield SimpleNamespace(commit=_noop, info={})

    async def _noop() -> None:
        return None

    max_resumes = settings.agent_run_max_resumes
    leases = [
        SimpleNamespace(run_id=uuid4(), organization_id=uuid4(), resume_count=0),
        SimpleNamespace(run_id=uuid4(), organization_id=uuid4(), resume_count=max_resumes),
    ]
    worker = FakeWorker(leases, fail_lost=False, requeue=False)
    monkeypatch.setattr(run_reaper, "_worker", worker)
    counts = await run_reaper.reap_expired_runs(session_factory=factory)
    assert counts == {"requeued": 0, "failed": 0}
    assert worker.requeued == [leases[0].run_id]


# ---------------------------------------------------------------- trust metrics


def snapshot(org: Any, **kw: Any) -> TrustMetricsSnapshot:
    base: dict[str, Any] = {
        "organization_id": org,
        "user_id": None,
        "message_id": "m1",
        "session_id": "s1",
        "trust_level": "high",
        "confidence_score": 0.9,
        "confidence_category": "high",
        "citation_support_score": 0.8,
        "verification_support_score": None,
        "not_found": False,
        "citation_validation_failed": False,
        "conflict_detected": False,
        "conflict_agreement_level": None,
        "unsupported_claims_removed": 0,
        "stale_source_warning": False,
        "stale_count": 0,
        "ocr_warning": False,
        "extraction_warning": False,
        "processing_warning": False,
        "evidence_quality_warning": False,
        "citation_count": 2,
        "retrieved_count": 5,
    }
    base.update(kw)
    return TrustMetricsSnapshot(**base)


@pytest.mark.asyncio
async def test_trust_metrics_record_links_langfuse_and_request_ids(
    db_session: AsyncSession,
) -> None:
    org = Organization(name="TM", slug=f"tm-{uuid4().hex}")
    db_session.add(org)
    await db_session.flush()
    service = TrustMetricsService()
    await service.record(db_session, snapshot(org.id, langfuse_trace_id="trace-1", request_id="r1"))
    await service.record(db_session, snapshot(org.id, message_id="m2"))
    rows = (
        (await db_session.execute(select(UsageEvent).where(UsageEvent.organization_id == org.id)))
        .scalars()
        .all()
    )
    by_message = {row.metadata_json["message_id"]: row.metadata_json for row in rows}
    assert by_message["m1"]["langfuse_trace_id"] == "trace-1"
    assert by_message["m1"]["request_id"] == "r1"
    assert "langfuse_trace_id" not in by_message["m2"] and "request_id" not in by_message["m2"]


@pytest.mark.asyncio
async def test_trust_metrics_record_never_raises() -> None:
    class Broken:
        async def create_usage_event(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError("db down")

    await TrustMetricsService(usage_repository=Broken()).record(  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        snapshot(uuid4()),
    )


# ---------------------------------------------------------------------- billing


@pytest.mark.asyncio
async def test_billing_customer_resolution_by_metadata(db_session: AsyncSession) -> None:
    org = Organization(name="Bill", slug=f"bill-{uuid4().hex}")
    other = Organization(name="Other", slug=f"other-{uuid4().hex}")
    db_session.add_all([org, other])
    await db_session.flush()
    await be._repo.add_customer(
        db_session, organization_id=org.id, provider="stripe", customer_id="cus_1"
    )
    resolve = be.resolve_organization
    assert (
        await resolve(db_session, provider="stripe", customer_id=None, metadata_org=str(org.id))
        == org.id
    )
    assert (
        await resolve(db_session, provider="stripe", customer_id="cus_1", metadata_org=None)
        == org.id
    )
    assert (
        await resolve(db_session, provider="stripe", customer_id="cus_1", metadata_org=str(org.id))
        == org.id
    )
    with pytest.raises(be.OrganizationMismatchError):
        await resolve(
            db_session, provider="stripe", customer_id="cus_1", metadata_org=str(other.id)
        )
    with pytest.raises(be.OrganizationMismatchError):
        await resolve(
            db_session, provider="stripe", customer_id="cus_other", metadata_org=str(org.id)
        )
    assert (
        await resolve(db_session, provider="stripe", customer_id=None, metadata_org=str(uuid4()))
        is None
    )
    assert await resolve(db_session, provider="stripe", customer_id=None, metadata_org="x") is None


# ------------------------------------------------------------------------- roles


@pytest.mark.asyncio
async def test_custom_role_update_changes_base_role(db_session: AsyncSession) -> None:
    org = Organization(name="Roles", slug=f"roles-{uuid4().hex}")
    db_session.add(org)
    await db_session.flush()
    repo = RolesRepository()
    role = await repo.create_custom_role(
        db_session,
        organization_id=org.id,
        name="Reviewer",
        description=None,
        base_role="viewer",
        permissions=["documents.read"],
        created_by_id=None,
    )
    updated = await repo.update_custom_role(
        db_session,
        role=role,
        name=None,
        description="d",
        base_role="member",
        permissions=None,
    )
    assert updated.base_role == "member" and updated.name == "Reviewer"
    assert updated.description == "d"
    assert [p.permission for p in updated.permissions] == ["documents.read"]
