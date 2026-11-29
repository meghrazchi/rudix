"""Remaining stream-reader branches of ``run_stream_http`` (coverage round 2)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from agent_worker_support import (
    AgentWorkerEnv,
    agent_env,  # noqa: F401  (fixture)
)
from redis_fakes import FakeRedis

from app.application.agents import run_stream_http as rsh
from app.application.agents.run_stream_http import RunState, RunStreamReader
from app.core.config import settings
from app.domains.agents.services.run_stream import buffer_key, build_entry

ORG = uuid4()
RUN = uuid4()


def state(status: str) -> RunState:
    return RunState(
        status=status,
        steps_executed=1,
        tool_calls_executed=1,
        error_code="boom" if status == "failed" else None,
        approval_id=None,
    )


def reader(*states: RunState | None, redis: Any = None) -> RunStreamReader:
    queue = list(states)

    async def load() -> RunState | None:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    return RunStreamReader(
        organization_id=ORG, run_id=RUN, last_event_id=0, redis=redis, load_state=load
    )


async def collect(reader_: RunStreamReader) -> list[str]:
    return [frame async for frame in reader_._end_if_terminal(buffer_key(ORG, RUN))]


@pytest.mark.asyncio
async def test_load_run_state_unknown_run_is_none(
    agent_env: AgentWorkerEnv,  # noqa: F811
) -> None:
    seeded = await agent_env.aseed()
    missing = await rsh.load_run_state(
        agent_env.factory, organization_id=seeded.organization_id, run_id=uuid4()
    )
    assert missing is None


@pytest.mark.asyncio
async def test_end_if_terminal_ignores_running_runs() -> None:
    assert await collect(reader(state("running"), redis=FakeRedis())) == []


@pytest.mark.asyncio
async def test_end_if_terminal_replays_a_buffered_terminal_event() -> None:
    redis = FakeRedis()
    entry = build_entry(1, "agent.run.completed", RUN, {"status": "completed"})
    await redis.rpush(buffer_key(ORG, RUN), entry)
    r = reader(state("completed"), redis=redis)
    frames = await collect(r)
    assert len(frames) == 1 and "event: agent.run.completed" in frames[0]
    assert r.finished is True and r.source == "database"


@pytest.mark.asyncio
async def test_end_if_terminal_gone_run_ends_stream() -> None:
    r = reader(None, redis=FakeRedis())
    assert await collect(r) == []
    assert r.finished is True


@pytest.mark.asyncio
async def test_end_if_terminal_derives_event_from_database_state() -> None:
    r = reader(state("failed"), redis=FakeRedis())
    frames = await collect(r)
    assert len(frames) == 1
    assert "event: agent.run.failed" in frames[0] and '"error_code":"boom"' in frames[0]
    assert r.finished is True and r.last_id == 1


@pytest.mark.asyncio
async def test_database_frames_stop_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_stream_poll_interval_ms", 1)
    r = reader(state("running"))
    r._deadline = 0.0
    frames = [frame async for frame in r._database_frames()]
    assert len(frames) == 1 and "run.status" in frames[0]
    assert r.finished is False


@pytest.mark.asyncio
async def test_database_frames_send_keepalives_while_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "agent_stream_poll_interval_ms", 1)
    monkeypatch.setattr(settings, "agent_stream_keepalive_seconds", 0.001)
    r = reader(state("running"))
    r._deadline = r._now() + 30
    stream = r._database_frames()
    first = await anext(stream)
    second = await anext(stream)
    await stream.aclose()
    assert "run.status" in first
    assert second == rsh.SSE_KEEPALIVE_FRAME


@pytest.mark.asyncio
async def test_close_pubsub_tolerates_missing_and_failing_methods() -> None:
    calls: list[str] = []

    class Partial:
        async def aclose(self) -> None:
            calls.append("aclose")

    class Failing:
        async def unsubscribe(self) -> None:
            calls.append("unsubscribe")
            raise RuntimeError("closed")

        async def aclose(self) -> None:
            calls.append("aclose")
            raise RuntimeError("closed")

    await rsh._close_pubsub(Partial())
    await rsh._close_pubsub(Failing())
    assert calls == ["aclose", "unsubscribe", "aclose"]
