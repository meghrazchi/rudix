"""Coverage for small worker modules: email tasks, notification helper, agent beat tasks."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.db.session as session_module
from app.core.config import settings
from app.models.notification import Notification
from app.workers import agent_tasks, async_runtime, email_tasks, notification_helper
from app.workers.base_task import TransientTaskError


def _use_session(monkeypatch: pytest.MonkeyPatch, session: AsyncSession, name: str) -> None:
    @asynccontextmanager
    async def factory() -> Any:
        yield session

    monkeypatch.setattr(session_module, name, factory)


# ── email_tasks ───────────────────────────────────────────────────────────────


class _FakeEmailService:
    def __init__(self, ok: bool, calls: list[dict[str, Any]]) -> None:
        self._ok = ok
        self._calls = calls

    async def send_email(self, session: Any, **kwargs: Any) -> bool:
        self._calls.append(kwargs)
        return self._ok


def _email_kwargs() -> dict[str, Any]:
    return {
        "organization_id": str(uuid4()),
        "user_id": str(uuid4()),
        "recipient_email": "a@example.com",
        "event_type": "upload_failed",
        "template_name": "t",
        "template_context": {"k": "v"},
        "subject": "Hi",
    }


@pytest.mark.parametrize("ok", [True, False])
async def test_send_email_async_success_and_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, ok: bool
) -> None:
    from app.domains.email.services import email_service

    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(email_service, "EmailService", lambda: _FakeEmailService(ok, calls))
    _use_session(monkeypatch, db_session, "SessionLocal")
    kwargs = _email_kwargs()
    if ok:
        await email_tasks._send_email_async(**kwargs)
    else:
        with pytest.raises(TransientTaskError):
            await email_tasks._send_email_async(**kwargs)
    assert len(calls) == 1
    assert calls[0]["recipient_email"] == "a@example.com"
    assert str(calls[0]["event_type"]) == "upload_failed"


def _patch_run_async(monkeypatch: pytest.MonkeyPatch, exc: Exception | None) -> list[Any]:
    seen: list[Any] = []

    def fake(coro: Any) -> None:
        coro.close()
        seen.append(True)
        if exc is not None:
            raise exc

    monkeypatch.setattr(email_tasks, "run_async", fake)
    return seen


def test_send_transactional_email_runs_and_swallows_unexpected_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _patch_run_async(monkeypatch, None)
    email_tasks.send_transactional_email.run(**_email_kwargs())
    assert seen == [True]

    seen = _patch_run_async(monkeypatch, RuntimeError("boom"))
    email_tasks.send_transactional_email.run(**_email_kwargs())
    assert seen == [True]


def test_send_transactional_email_reraises_transient(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_run_async(monkeypatch, TransientTaskError("later"))
    with pytest.raises(TransientTaskError):
        email_tasks.send_transactional_email.run(**_email_kwargs())


def test_dispatch_email_enqueues_or_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(
        email_tasks.send_transactional_email, "apply_async", lambda **kw: sent.append(kw)
    )
    kwargs = _email_kwargs()

    monkeypatch.setattr(settings, "email_enabled", False)
    email_tasks.dispatch_email(**kwargs)
    assert sent == []

    monkeypatch.setattr(settings, "email_enabled", True)
    email_tasks.dispatch_email(**kwargs)
    assert sent == [{"kwargs": kwargs}]


def test_dispatch_email_swallows_broker_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(**_: Any) -> None:
        raise ConnectionError("broker down")

    monkeypatch.setattr(email_tasks.send_transactional_email, "apply_async", boom)
    monkeypatch.setattr(settings, "email_enabled", True)
    email_tasks.dispatch_email(**_email_kwargs())  # does not raise


# ── notification_helper ───────────────────────────────────────────────────────


def test_notification_parse_optional_uuid() -> None:
    value = uuid4()
    assert notification_helper._parse_optional_uuid(str(value)) == value
    assert notification_helper._parse_optional_uuid(None) is None
    assert notification_helper._parse_optional_uuid("nope") is None


async def test_emit_notification_async_persists_row(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_session(monkeypatch, db_session, "SessionLocal")
    org, user = uuid4(), uuid4()
    await notification_helper._emit_notification_async(
        organization_id=org,
        user_id=user,
        event_type="upload_indexed",
        severity="info",
        title="Done",
        message="m",
        href="/x",
        source_id="src",
    )
    rows = (await db_session.execute(select(Notification))).scalars().all()
    assert len(rows) == 1
    assert rows[0].organization_id == org and rows[0].user_id == user
    assert rows[0].title == "Done" and rows[0].source_id == "src"


def test_emit_notification_skips_invalid_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(async_runtime, "run_async", lambda coro: pytest.fail("must not run"))
    notification_helper.emit_notification(
        organization_id=None, user_id=str(uuid4()), event_type="x", severity="info", title="t"
    )
    notification_helper.emit_notification(
        organization_id=str(uuid4()), user_id="bad", event_type="x", severity="info", title="t"
    )


def test_emit_notification_runs_and_swallows_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    results: list[Exception | None] = [None, RuntimeError("db down")]
    ran: list[bool] = []

    def fake(coro: Any) -> None:
        coro.close()
        ran.append(True)
        exc = results.pop(0)
        if exc:
            raise exc

    monkeypatch.setattr(async_runtime, "run_async", fake)
    for _ in range(2):
        notification_helper.emit_notification(
            organization_id=str(uuid4()),
            user_id=str(uuid4()),
            event_type="upload_indexed",
            severity="info",
            title="t",
        )
    assert ran == [True, True]


# ── agent_tasks ───────────────────────────────────────────────────────────────


async def test_expire_pending_runs_in_maintenance_session(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _use_session(monkeypatch, db_session, "maintenance_session")
    result = await agent_tasks._expire_pending()
    assert result == {"expired": 0, "runs_failed": 0}


def test_expire_task_delegates_to_run_async(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(coro: Any) -> dict[str, int]:
        coro.close()
        return {"expired": 2, "runs_failed": 1}

    monkeypatch.setattr(agent_tasks, "run_async", fake)
    assert agent_tasks.expire_agent_approvals.run() == {"expired": 2, "runs_failed": 1}


def test_lease_owner_uses_task_id_or_local_fallback() -> None:
    class T:
        def __init__(self, tid: Any) -> None:
            self.request = type("R", (), {"id": tid})()

    assert agent_tasks._lease_owner(T("abc")) == "abc"  # type: ignore[arg-type]
    assert agent_tasks._lease_owner(T(None)).startswith("local-")  # type: ignore[arg-type]


def test_agent_run_tasks_forward_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.application.agents import run_reaper, worker_execution

    captured: list[dict[str, Any]] = []

    async def fake_run(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {"ok": True}

    async def fake_reap() -> dict[str, int]:
        return {"requeued": 1}

    monkeypatch.setattr(worker_execution, "run_agent_task", fake_run)
    monkeypatch.setattr(run_reaper, "reap_expired_runs", fake_reap)

    assert agent_tasks.execute_agent_run.apply(args=("r1", "o1")).get() == {"ok": True}
    assert agent_tasks.resume_agent_run.apply(args=("r2", "o2", "ap")).get() == {"ok": True}
    assert agent_tasks.reap_agent_runs.apply().get() == {"requeued": 1}
    assert captured[0]["task_name"] == "agents.run.execute"
    assert captured[0]["run_id"] == "r1" and captured[0]["organization_id"] == "o1"
    assert captured[1]["task_name"] == "agents.run.resume"
    assert captured[1]["approval_id"] == "ap"
