"""Chunk tenant backfill runner and task, with a scripted session (no PostgreSQL needed)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.core.config import settings
from app.workers import chunk_backfill_tasks as cbt
from app.workers.base_task import TransientTaskError


class _Result:
    def __init__(self, row: Any = None, scalar: Any = None) -> None:
        self._row = row
        self._scalar = scalar

    def one(self) -> Any:
        return self._row

    def scalar_one(self) -> Any:
        return self._scalar


class _Session:
    def __init__(self, results: list[_Result]) -> None:
        self.results = results
        self.statements: list[tuple[str, Any]] = []
        self.rolled_back = False

    @asynccontextmanager
    async def begin(self) -> Any:
        yield self

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        self.statements.append((str(statement), params))
        if str(statement).startswith("SET LOCAL"):
            return _Result()
        return self.results.pop(0)

    async def rollback(self) -> None:
        self.rolled_back = True


def _scope(session: _Session) -> Any:
    @asynccontextmanager
    async def scope() -> Any:
        yield session

    return scope


def _row(scanned: int, updated: int, last_id: Any) -> SimpleNamespace:
    return SimpleNamespace(scanned=scanned, updated=updated, last_id=last_id)


def test_progress_as_dict_and_batch_done() -> None:
    cursor = uuid4()
    progress = cbt.BackfillProgress(cursor=cursor, batches=2, updated=5)
    assert progress.as_dict() == {
        "cursor": str(cursor),
        "batches": 2,
        "updated": 5,
        "finished": False,
    }
    assert cbt.BackfillProgress(cursor=None).as_dict()["cursor"] is None
    assert cbt.BackfillBatch(scanned=0, updated=0, last_id=None).done is True
    assert cbt.BackfillBatch(scanned=1, updated=1, last_id=cursor).done is False


def test_default_session_scope_is_maintenance_session(monkeypatch: pytest.MonkeyPatch) -> None:
    sentinel = object()
    monkeypatch.setattr(cbt, "maintenance_session", lambda: sentinel)
    assert cbt.default_session_scope() is sentinel


async def test_run_backfill_batch_sets_timeouts_and_records_metric(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    last = uuid4()
    session = _Session([_Result(row=_row(10, 7, str(last)))])
    recorded: list[int] = []
    monkeypatch.setattr(cbt, "record_chunk_backfill_rows", recorded.append)
    cursor = uuid4()

    batch = await cbt.run_backfill_batch(
        cursor=cursor, batch_size=50, session_scope=_scope(session)
    )

    assert (batch.scanned, batch.updated, batch.last_id) == (10, 7, last)
    assert recorded == [7]
    lock, stmt, main = session.statements
    assert f"{settings.chunk_backfill_lock_timeout_ms}ms" in lock[0]
    assert f"{settings.chunk_backfill_statement_timeout_ms}ms" in stmt[0]
    assert main[1] == {"cursor": str(cursor), "batch_size": 50}


async def test_run_backfill_batch_final_empty_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    session = _Session([_Result(row=_row(None, None, None))])
    monkeypatch.setattr(cbt, "record_chunk_backfill_rows", lambda _n: None)
    batch = await cbt.run_backfill_batch(cursor=None, session_scope=_scope(session))
    assert (batch.scanned, batch.updated, batch.last_id) == (0, 0, None)
    assert session.statements[-1][1] == {
        "cursor": None,
        "batch_size": int(settings.chunk_backfill_batch_size),
    }


async def test_count_remaining_rolls_back() -> None:
    session = _Session([_Result(scalar=12)])
    assert await cbt.count_remaining(session_scope=_scope(session)) == 12
    assert session.rolled_back is True
    assert await cbt.count_remaining(session_scope=_scope(_Session([_Result(scalar=None)]))) == 0


async def test_backfill_walks_batches_until_done_and_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = uuid4(), uuid4()
    batches = [
        cbt.BackfillBatch(3, 3, a),
        cbt.BackfillBatch(2, 1, b),
        cbt.BackfillBatch(0, 0, None),
    ]
    cursors: list[Any] = []

    async def fake_batch(*, cursor: Any, batch_size: Any, session_scope: Any) -> Any:
        cursors.append(cursor)
        return batches.pop(0)

    monkeypatch.setattr(cbt, "run_backfill_batch", fake_batch)
    seen: list[int] = []
    progress = await cbt.backfill(on_batch=lambda batch, prog: seen.append(prog.updated))
    assert progress.finished is True
    assert (progress.batches, progress.updated, progress.cursor) == (2, 4, b)
    assert cursors == [None, a, b]
    assert seen == [3, 4]


async def test_backfill_stops_at_max_batches(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_batch(**_: Any) -> Any:
        return cbt.BackfillBatch(1, 1, uuid4())

    monkeypatch.setattr(cbt, "run_backfill_batch", fake_batch)
    progress = await cbt.backfill(max_batches=2)
    assert progress.batches == 2 and progress.finished is False


def test_parse_cursor() -> None:
    value = uuid4()
    assert cbt._parse_cursor(str(value)) == value
    assert cbt._parse_cursor(None) is None
    assert cbt._parse_cursor("") is None


def _patch_task(monkeypatch: pytest.MonkeyPatch, outcome: Any) -> list[dict[str, Any]]:
    enqueued: list[dict[str, Any]] = []

    def fake_run(coro: Any) -> Any:
        coro.close()
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(cbt, "run_async", fake_run)
    monkeypatch.setattr(cbt.backfill_chunk_tenant, "apply_async", lambda **kw: enqueued.append(kw))
    return enqueued


def test_task_reenqueues_from_new_cursor_when_unfinished(monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = uuid4()
    enqueued = _patch_task(
        monkeypatch, cbt.BackfillProgress(cursor=cursor, batches=3, updated=9, finished=False)
    )
    result = cbt.backfill_chunk_tenant.run(cursor=None, max_batches=3, total_updated=10)
    assert result["total_updated"] == 19 and result["finished"] is False
    assert enqueued == [{"kwargs": {"cursor": str(cursor), "max_batches": 3, "total_updated": 19}}]


def test_task_stops_when_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    enqueued = _patch_task(
        monkeypatch, cbt.BackfillProgress(cursor=None, batches=1, updated=2, finished=True)
    )
    result = cbt.backfill_chunk_tenant.run()
    assert result["finished"] is True and result["total_updated"] == 2
    assert enqueued == []


@pytest.mark.parametrize("orig", [ValueError("lock timeout"), None])
def test_task_turns_database_errors_into_transient(
    monkeypatch: pytest.MonkeyPatch, orig: Exception | None
) -> None:
    _patch_task(monkeypatch, DBAPIError("SELECT 1", {}, orig))  # type: ignore[arg-type]
    with pytest.raises(TransientTaskError, match="chunk backfill batch failed"):
        cbt.backfill_chunk_tenant.run(cursor=str(uuid4()))
