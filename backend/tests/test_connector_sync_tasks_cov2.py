"""Connector sync task wrappers: schedule poll, stale reap, failure marking, terminal hook."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from app.workers import connector_sync_tasks as cst
from app.workers.base_task import PermanentTaskError


class _Session:
    @asynccontextmanager
    async def begin(self) -> Any:
        yield self


def _factory(session: Any) -> Any:
    @asynccontextmanager
    async def factory() -> Any:
        yield session

    return factory


def _close_run_async(result: Any = None) -> Any:
    def fake(coro: Any) -> Any:
        coro.close()
        return result

    return fake


async def test_run_sync_async_rejects_bad_uuid() -> None:
    with pytest.raises(PermanentTaskError, match="Invalid UUID"):
        await cst._run_sync_async(sync_run_id="nope", organization_id=str(uuid4()))


async def test_run_sync_async_maps_engine_error_and_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id, org_id = uuid4(), uuid4()
    engine = MagicMock()
    engine.run_sync = AsyncMock(side_effect=cst.SyncEngineError("bad run"))
    monkeypatch.setattr(cst, "ConnectorSyncEngine", lambda **_: engine)
    with pytest.raises(PermanentTaskError, match="bad run"):
        await cst._run_sync_async(sync_run_id=str(run_id), organization_id=str(org_id))

    engine.run_sync = AsyncMock(
        return_value=SimpleNamespace(
            status="completed",
            items_seen=3,
            items_upserted=2,
            items_deleted=1,
            pages_committed=1,
            requeue_after_seconds=None,
        )
    )
    out = await cst._run_sync_async(
        sync_run_id=str(run_id), organization_id=str(org_id), lease_owner="w1"
    )
    assert out["status"] == "completed" and out["items_deleted"] == 1
    assert engine.run_sync.await_args.kwargs["lease_owner"] == "w1"


def test_requeue_enqueues_same_run(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(cst.run_connector_sync, "apply_async", lambda **kw: sent.append(kw))
    cst._requeue(sync_run_id="r", organization_id="o", countdown=30)
    assert sent == [{"kwargs": {"sync_run_id": "r", "organization_id": "o"}, "countdown": 30}]


async def test_mark_run_failed_ignores_invalid_ids() -> None:
    await cst._mark_run_failed_async(sync_run_id="x", organization_id="y", error_message="e")


@pytest.mark.parametrize("status", ["running", "queued", "completed", None])
async def test_mark_run_failed_only_fails_unfinished_runs(
    monkeypatch: pytest.MonkeyPatch, status: str | None
) -> None:
    run = None if status is None else SimpleNamespace(status=status, lease_owner=None)
    engine = MagicMock()
    engine.get_sync_run = AsyncMock(return_value=run)
    engine._fail_run = AsyncMock()
    monkeypatch.setattr(cst, "ConnectorSyncEngine", lambda **_: engine)
    monkeypatch.setattr(cst, "SessionLocal", _factory(_Session()))
    await cst._mark_run_failed_async(
        sync_run_id=str(uuid4()), organization_id=str(uuid4()), error_message="boom"
    )
    if status in ("running", "queued"):
        engine._fail_run.assert_awaited_once()
        assert engine._fail_run.await_args.args[2] == "boom"
        assert engine._fail_run.await_args.kwargs["error_code"] == "task_terminal_failure"
    else:
        engine._fail_run.assert_not_awaited()


async def test_mark_run_failed_swallows_database_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = MagicMock()
    engine.get_sync_run = AsyncMock(side_effect=RuntimeError("db"))
    monkeypatch.setattr(cst, "ConnectorSyncEngine", lambda **_: engine)
    monkeypatch.setattr(cst, "SessionLocal", _factory(_Session()))
    await cst._mark_run_failed_async(
        sync_run_id=str(uuid4()), organization_id=str(uuid4()), error_message="boom"
    )


async def test_poll_schedule_dispatches_each_due_run(monkeypatch: pytest.MonkeyPatch) -> None:
    due = [(uuid4(), uuid4()), (uuid4(), uuid4())]
    engine = MagicMock()
    engine.dispatch_due_syncs = AsyncMock(return_value=due)
    monkeypatch.setattr(cst, "ConnectorSyncEngine", lambda **_: engine)
    monkeypatch.setattr(cst, "maintenance_session", _factory(_Session()))
    notify = AsyncMock(return_value=0)
    monkeypatch.setattr(cst, "notify_expiring_keys", notify)
    sent: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        cst.celery_app, "send_task", lambda name, kwargs: sent.append((name, kwargs))
    )
    assert await cst._poll_schedule_async() == {"dispatched": 2}
    assert sent[0] == (
        "connectors.sync.run",
        {"sync_run_id": str(due[0][0]), "organization_id": str(due[0][1])},
    )

    engine.dispatch_due_syncs = AsyncMock(return_value=[])
    sent.clear()
    assert await cst._poll_schedule_async() == {"dispatched": 0}
    assert sent == []
    assert notify.await_count == 2


async def test_reap_stale_requeues_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [(uuid4(), uuid4())]
    reap = AsyncMock(return_value=rows)
    monkeypatch.setattr(cst, "reap_stale_runs", reap)
    monkeypatch.setattr(cst, "count_stalled_runs", AsyncMock(return_value={"running": 2}))
    stalled: list[tuple[str, int]] = []
    monkeypatch.setattr(cst, "set_connector_sync_stalled", lambda *a: stalled.append(a))
    monkeypatch.setattr(cst, "maintenance_session", _factory(_Session()))
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(cst.celery_app, "send_task", lambda name, kwargs: sent.append(kwargs))
    deferred: list[str] = []
    monkeypatch.setattr(cst, "record_connector_sync_deferred", deferred.append)

    assert await cst._reap_stale_async() == {"requeued": 1}
    assert deferred == ["stale"]
    assert stalled == [("running", 2)]
    assert sent == [{"sync_run_id": str(rows[0][0]), "organization_id": str(rows[0][1])}]

    reap.return_value = []
    assert await cst._reap_stale_async() == {"requeued": 0}


def test_beat_tasks_delegate_to_run_async(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cst, "run_async", _close_run_async({"dispatched": 4}))
    assert cst.poll_connector_sync_schedule.run() == {"dispatched": 4}
    assert cst.reap_stale_connector_syncs.run() == {"dispatched": 4}


def test_run_connector_sync_requeues_when_engine_asks(monkeypatch: pytest.MonkeyPatch) -> None:
    requeued: list[dict[str, Any]] = []
    monkeypatch.setattr(cst, "_requeue", lambda **kw: requeued.append(kw))
    monkeypatch.setattr(cst, "run_async", _close_run_async({"requeue_after_seconds": 45}))
    out = cst.run_connector_sync.run(sync_run_id="r", organization_id="o")
    assert out == {"requeue_after_seconds": 45}
    assert requeued == [{"sync_run_id": "r", "organization_id": "o", "countdown": 45}]

    requeued.clear()
    monkeypatch.setattr(cst, "run_async", _close_run_async({"requeue_after_seconds": None}))
    cst.run_connector_sync.run(sync_run_id="r", organization_id="o")
    assert requeued == []


def test_run_connector_sync_retries_transient_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    from celery.exceptions import Retry

    from app.workers.base_task import TransientTaskError

    def fake(coro: Any) -> Any:
        coro.close()
        raise TransientTaskError("later")

    monkeypatch.setattr(cst, "run_async", fake)
    with pytest.raises((Retry, TransientTaskError)):
        cst.run_connector_sync.run(sync_run_id="r", organization_id="o")


def test_terminal_failure_marks_run_and_emails(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import email_helper

    marks: list[Any] = []

    def fake_run(coro: Any) -> None:
        marks.append(coro.cr_frame.f_locals)
        coro.close()

    monkeypatch.setattr(cst, "run_async", fake_run)
    emails: list[dict[str, Any]] = []
    monkeypatch.setattr(
        email_helper, "emit_connector_sync_failure_email", lambda **kw: emails.append(kw)
    )
    task = cst.run_connector_sync
    task.on_terminal_failure(
        exc=RuntimeError("provider down"),
        args=(),
        kwargs={
            "sync_run_id": str(uuid4()),
            "organization_id": str(uuid4()),
            "owner_user_id": "u1",
            "connector_name": "Drive",
        },
    )
    assert marks and marks[0]["error_message"] == "Unexpected error (RuntimeError)."
    assert emails[0]["connector_name"] == "Drive" and emails[0]["user_id"] == "u1"
    assert emails[0]["error_summary"] == "Unexpected error (RuntimeError)."


def test_terminal_failure_without_ids_is_a_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cst, "run_async", lambda coro: pytest.fail("must not run"))
    cst.run_connector_sync.on_terminal_failure(exc=RuntimeError("x"), args=(), kwargs={})


def test_terminal_failure_swallows_helper_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers import email_helper

    def boom(coro: Any) -> None:
        coro.close()
        raise RuntimeError("loop gone")

    monkeypatch.setattr(cst, "run_async", boom)

    def email_boom(**_: Any) -> None:
        raise RuntimeError("smtp")

    monkeypatch.setattr(email_helper, "emit_connector_sync_failure_email", email_boom)
    cst.run_connector_sync.on_terminal_failure(
        exc=RuntimeError("x"),
        args=(),
        kwargs={"sync_run_id": str(uuid4()), "organization_id": str(UUID(int=1))},
    )
