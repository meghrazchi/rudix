"""A failing answer or retrieval cache is a miss, never a failed chat run, and a
deployment-setting change misses the cache (1.2.0, R12-08)."""

from __future__ import annotations

from typing import Any

import pytest
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline import cache_keys
from app.application.chat.pipeline.cache_keys import settings_digest
from app.application.chat.pipeline.stages import _retrieval_cache, answer_cache
from app.core.config import settings

_KEYS = "app.application.chat.pipeline.cache_keys.compute_permission_fingerprint"


async def _raise(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("cache dependency down")


async def test_fingerprint_failure_is_a_miss_and_the_run_still_answers(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    monkeypatch.setattr(_KEYS, _raise)

    ctx = await run_pipeline(db_session, world.principal)

    assert ctx.generation.answer and ctx.generation.not_found is False
    assert world.calls("answer") == 1
    assert ctx.cache.answer_hit is None and ctx.cache.answer_lookup is None
    # Computed once: the retrieval cache sees no fingerprint and skips, retrieval runs.
    assert ctx.cache.fingerprint_resolved is True and ctx.cache.fingerprint is None
    assert ctx.cache.retrieval_hit is False
    assert ctx.retrieval.retrieved_chunks


async def test_index_generation_failure_is_a_retrieval_and_answer_miss(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    redis = install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    monkeypatch.setattr(answer_cache, "index_generation", _raise)
    monkeypatch.setattr(_retrieval_cache, "index_generation", _raise)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert world.calls("answer") == 2
    assert first.cache.retrieval_hit is False and second.cache.retrieval_hit is False
    assert second.cache.answer_hit is None
    assert second.retrieval.retrieved_chunks
    assert not [key for key in redis.keyspace.strings if ":chat_retrieval:" in key]


async def test_store_failures_after_the_commit_never_fail_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    monkeypatch.setattr(answer_cache, "store_answer", _raise)
    monkeypatch.setattr(_retrieval_cache, "write_many", _raise)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert first.persist.assistant_message is not None
    assert second.persist.assistant_message is not None
    assert first.cache.answer_lookup is not None
    assert second.cache.answer_hit is None and second.cache.retrieval_hit is False
    assert world.calls("answer") == 2


async def test_deployment_setting_changes_miss_the_cache(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    first = await run_pipeline(db_session, world.principal)
    digest = settings_digest(first)

    for name, value in (
        ("feature_enable_language_aware_rag", not settings.feature_enable_language_aware_rag),
        ("answer_language_workspace_default", "de"),
        ("feature_enable_parent_context_expansion", False),
        ("feature_enable_table_aware_retrieval", False),
        ("feature_enable_ocr_quality_downranking", False),
        ("confidence_ocr_low_multiplier", 0.5),
        ("rerank_mmr_duplicate_similarity_threshold", 0.5),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(settings, name, value)
            assert settings_digest(first) != digest, name

    monkeypatch.setattr(settings, "confidence_freshness_stale_penalty", 0.3)
    second = await run_pipeline(db_session, world.principal)
    assert second.cache.answer_hit is None
    assert world.calls("answer") == 2


def test_cache_failure_record_logs_the_error_class_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, Any]] = []
    counts: list[tuple[str, str]] = []
    monkeypatch.setattr(cache_keys, "log_query_event", lambda **kw: events.append(kw))
    monkeypatch.setattr(cache_keys, "record_chat_result_cache", lambda c, r: counts.append((c, r)))

    class _Req:
        organization_id = "org"
        user_id = "user"

    class _Ctx:
        request = _Req()

    cache_keys.record_cache_failure(_Ctx(), "answer", ValueError("secret text"))  # type: ignore[arg-type]

    assert counts == [("answer", "error")]
    assert events[0]["error"] == "ValueError"
    assert "secret text" not in str(events)
