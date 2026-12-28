"""Identical questions asked at the same time pay for one generation (token efficiency)."""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Any

import pytest
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from chat_golden_providers import RecordingChatProvider
from chat_golden_support import SeedDoc
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline import single_flight
from app.application.chat.pipeline.stages import answer_cache
from app.application.chat.pipeline.stages.generate import GenerateStage
from app.application.chat.pipeline.stages.persist import PersistStage
from app.application.chat.pipeline.stages.retrieve import RetrieveStage
from app.application.chat.pipeline.stages.verify import VerifyStage
from app.core import metrics_tokens
from app.core.cache_invalidation import apply_invalidations
from app.core.config import settings

pytestmark = pytest.mark.asyncio


@pytest.fixture
def results(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    monkeypatch.setattr(answer_cache, "record_single_flight", seen.append)
    return seen


def _lead_until(monkeypatch: pytest.MonkeyPatch, before_release: Any) -> list[Any]:
    """The next question finds a leader; ``before_release`` runs while it waits."""
    real_lead = single_flight.lead
    flights: list[Any] = []

    def lead(organization_id: Any, version: int, exact_key: str) -> Any:
        flight = real_lead(organization_id, version, exact_key)
        assert flight is not None

        async def end() -> None:
            await before_release()
            flight.release()

        flights.append(asyncio.ensure_future(end()))
        monkeypatch.setattr(answer_cache, "lead", real_lead)
        return real_lead(organization_id, version, exact_key)

    monkeypatch.setattr(answer_cache, "lead", lead)
    return flights


async def _miss_then_hit(monkeypatch: pytest.MonkeyPatch) -> None:
    """The first read of the answer cache misses (the leader has not stored it yet)."""
    real_read = answer_cache.read_answer

    async def first_read(scope: Any, key: str) -> Any:
        monkeypatch.setattr(answer_cache, "read_answer", real_read)
        version, _entry = await real_read(scope, key)
        return version, None

    monkeypatch.setattr(answer_cache, "read_answer", first_read)


async def _nothing() -> None:
    return None


async def test_a_follower_reads_the_leaders_answer(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, results: list[str]
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    first = await run_pipeline(db_session, world.principal)
    assert single_flight._FLIGHTS == {}
    await _miss_then_hit(monkeypatch)
    _lead_until(monkeypatch, _nothing)

    second = await run_pipeline(db_session, world.principal)

    assert results == ["shared"]
    assert world.calls("answer") == 1
    assert second.generation.answer == first.generation.answer
    assert second.cache.answer_hit is not None and second.cache.flight is None


async def test_a_leader_without_a_reusable_answer_costs_only_the_wait(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, results: list[str]
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    _lead_until(monkeypatch, _nothing)

    ctx = await run_pipeline(db_session, world.principal)

    assert results == ["not_reusable"]
    assert world.calls("answer") == 1
    assert ctx.cache.answer_hit is None


@pytest.mark.isolation
async def test_an_answer_from_before_an_access_change_is_not_shared(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, results: list[str]
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    await run_pipeline(db_session, world.principal)
    await _miss_then_hit(monkeypatch)

    async def access_changes() -> None:
        await apply_invalidations({"org": {str(world.organization.id)}, "user": set()})

    _lead_until(monkeypatch, access_changes)
    ctx = await run_pipeline(db_session, world.principal)

    assert results == ["not_reusable"]
    assert ctx.cache.answer_hit is None
    assert world.calls("answer") == 2


async def test_a_slow_leader_is_left_behind(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, results: list[str]
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_answer_single_flight_wait_seconds", 0.01)
    world = await make_world(db_session, monkeypatch)

    async def never() -> None:
        await asyncio.sleep(60)

    flights = _lead_until(monkeypatch, never)
    await run_pipeline(db_session, world.principal)
    flights[0].cancel()
    single_flight._FLIGHTS.clear()

    assert results == ["timeout"]
    assert world.calls("answer") == 1


async def test_a_failed_run_releases_its_flight(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    led: list[int] = []

    async def broken(self: RetrieveStage, ctx: Any) -> Any:
        led.append(len(single_flight._FLIGHTS))
        raise RuntimeError("retrieval is down")

    monkeypatch.setattr(RetrieveStage, "run", broken)
    with pytest.raises(Exception):  # noqa: B017 - any failure of the run
        await run_pipeline(db_session, world.principal)
    assert led == [1]
    assert single_flight._FLIGHTS == {}


async def test_the_wait_is_a_small_share_of_the_remaining_deadline(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    assert ctx.budget_deadline is None
    assert answer_cache._wait_seconds(ctx) == settings.chat_answer_single_flight_wait_seconds == 5.0
    ctx.budget_deadline = perf_counter() + 4.0
    assert 0.9 < answer_cache._wait_seconds(ctx) <= 1.0
    ctx.budget_deadline = perf_counter() - 1.0
    assert answer_cache._wait_seconds(ctx) == 0.0


def _leading_at_start_of(monkeypatch: pytest.MonkeyPatch, *stages: type[Any]) -> list[bool]:
    """Whether the run still leads its question when each of ``stages`` starts."""
    seen: list[bool] = []

    def spy(stage: type[Any]) -> None:
        real = stage.run

        async def run(self: Any, ctx: Any) -> Any:
            seen.append(bool(single_flight._FLIGHTS))
            return await real(self, ctx)

        monkeypatch.setattr(stage, "run", run)

    for stage in stages:
        spy(stage)
    return seen


async def test_a_reusable_answer_is_led_until_it_is_stored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    leading = _leading_at_start_of(monkeypatch, GenerateStage, VerifyStage, PersistStage)
    await run_pipeline(db_session, world.principal)
    assert leading == [True, True, True]
    assert single_flight._FLIGHTS == {}


async def test_a_degraded_run_lets_the_others_go_before_generation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", True)
    provider = RecordingChatProvider(fail_kinds=frozenset({"conflict"}))
    docs = [SeedDoc("sf-a", "Leave is ten days.", 0.93), SeedDoc("sf-b", "Leave is two.", 0.88)]
    world = await make_world(db_session, monkeypatch, docs=docs, provider=provider)
    leading = _leading_at_start_of(monkeypatch, RetrieveStage, GenerateStage, PersistStage)
    await run_pipeline(db_session, world.principal)
    assert leading == [True, False, False]


async def test_a_final_answer_that_is_not_stored_is_not_waited_for(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(answer_cache, "_cacheable", lambda _ctx: False)
    world = await make_world(db_session, monkeypatch)
    leading = _leading_at_start_of(monkeypatch, VerifyStage, PersistStage)
    await run_pipeline(db_session, world.principal)
    assert leading == [True, False]


async def test_an_answer_with_unchecked_topics_is_not_shared(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R19-05: a question nobody could check for restricted topics is answered per person."""

    class UncheckedGuard:
        unchecked = True

        async def check(self, _texts: list[str], *, stage: str) -> None:
            return None

    install_fake_redis(monkeypatch)
    real_run = RetrieveStage.run

    async def run(self: Any, ctx: Any) -> Any:
        ctx.config.topic_guard = UncheckedGuard()
        return await real_run(self, ctx)

    monkeypatch.setattr(RetrieveStage, "run", run)
    world = await make_world(db_session, monkeypatch)
    leading = _leading_at_start_of(monkeypatch, RetrieveStage, GenerateStage, PersistStage)
    await run_pipeline(db_session, world.principal)
    await run_pipeline(db_session, world.principal)
    assert leading == [True, False, False] * 2
    assert world.calls("answer") == 2


async def test_switched_off_nobody_leads(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_answer_single_flight_enabled", False)
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    assert ctx.cache.flight is None
    assert world.calls("answer") == 1


async def test_the_result_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(metrics_tokens, "is_metrics_enabled", lambda: True)
    name = "rudix_chat_single_flight_total"
    before = metrics_tokens.registry.get_sample_value(name, {"result": "shared"}) or 0.0
    metrics_tokens.record_single_flight("shared")
    assert metrics_tokens.registry.get_sample_value(name, {"result": "shared"}) == before + 1.0
