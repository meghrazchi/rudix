"""Result-cache bypass of cold evaluation runs (1.2.0, R12-11)."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from pydantic import TypeAdapter

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")

from app.application.chat.pipeline.stages._retrieval_cache import NAMESPACE_RETRIEVAL
from app.clients import redis_client as redis_module
from app.core import cache
from app.core.cache import OrgScope, get_or_load
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.result_cache_bypass import (
    RESULT_CACHE_NAMESPACES,
    bypass_result_caches,
    namespace_bypassed,
)
from app.domains.chat.services.answer_cache import NAMESPACE_ANSWER, NAMESPACE_ANSWER_SEMANTIC
from app.domains.chat.services.query_embedding_cache import NAMESPACE_QUERY_EMBEDDING
from app.domains.chat.services.query_rewrite_cache import NAMESPACE_QUERY_REWRITE
from app.domains.chat.services.rerank_dedicated import NAMESPACE_RERANK_SCORE
from tests.redis_fakes import FakeClock, FakeRedis

_INT = TypeAdapter(int)


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeRedis]:
    clock = FakeClock(1_800_000_000_000)
    redis = FakeRedis(clock=clock)
    monkeypatch.setattr(redis_module, "redis_client", redis)
    monkeypatch.setattr(settings, "redis_cache_url", None)
    monkeypatch.setattr(settings, "cache_enabled", True)
    monkeypatch.setattr(cache, "now_ms", clock)
    yield redis


def test_namespaces_match_the_owning_services() -> None:
    assert RESULT_CACHE_NAMESPACES == {
        NAMESPACE_QUERY_EMBEDDING,
        NAMESPACE_QUERY_REWRITE,
        NAMESPACE_RETRIEVAL,
        NAMESPACE_RERANK_SCORE,
        NAMESPACE_ANSWER,
        NAMESPACE_ANSWER_SEMANTIC,
    }


def test_bypass_is_scoped_to_the_block() -> None:
    assert not namespace_bypassed(NAMESPACE_ANSWER)
    with bypass_result_caches():
        assert namespace_bypassed(NAMESPACE_ANSWER)
        # Configuration caches are never bypassed.
        assert not namespace_bypassed(cache.NAMESPACE_AUTH_PRINCIPAL)
    assert not namespace_bypassed(NAMESPACE_ANSWER)
    with bypass_result_caches(enabled=False):
        assert not namespace_bypassed(NAMESPACE_ANSWER)


@pytest.mark.asyncio
async def test_bypass_does_not_leak_into_other_tasks() -> None:
    seen: list[bool] = []

    async def other() -> None:
        seen.append(namespace_bypassed(NAMESPACE_ANSWER))

    task = asyncio.create_task(other())
    with bypass_result_caches():
        await task
    assert seen == [False]


@pytest.mark.asyncio
async def test_get_or_load_neither_reads_nor_writes_when_bypassed(
    fake_redis: FakeRedis,
) -> None:
    scope = OrgScope(uuid4())
    calls: list[int] = []

    async def loader() -> int:
        calls.append(1)
        return len(calls)

    async def load(namespace: str) -> int:
        return await get_or_load(
            scope=scope, namespace=namespace, key_id="k", ttl=30, adapter=_INT, loader=loader
        )

    assert await load(NAMESPACE_QUERY_EMBEDDING) == 1  # stored
    with bypass_result_caches():
        assert await load(NAMESPACE_QUERY_EMBEDDING) == 2  # not read
        assert await load("other_ns") == 3  # a non-result namespace still caches
        assert await load("other_ns") == 3
    assert await load(NAMESPACE_QUERY_EMBEDDING) == 1  # the cold call stored nothing


@pytest.mark.asyncio
async def test_read_and_write_many_are_no_ops_when_bypassed(fake_redis: FakeRedis) -> None:
    scope = OrgScope(uuid4())
    version, hits = await read_many(
        scope=scope, namespace=NAMESPACE_ANSWER, key_ids=["a"], adapter=_INT
    )
    assert version is not None and hits == {}
    await write_many(
        scope=scope,
        version=version,
        namespace=NAMESPACE_ANSWER,
        values={"a": 5},
        ttl=30,
        adapter=_INT,
    )
    with bypass_result_caches():
        bypassed_version, bypassed_hits = await read_many(
            scope=scope, namespace=NAMESPACE_ANSWER, key_ids=["a"], adapter=_INT
        )
        assert bypassed_version is None and bypassed_hits == {}
        # A write under a version read before the block is still dropped.
        await write_many(
            scope=scope,
            version=version,
            namespace=NAMESPACE_ANSWER,
            values={"b": 6},
            ttl=30,
            adapter=_INT,
        )
    _, after = await read_many(
        scope=scope, namespace=NAMESPACE_ANSWER, key_ids=["a", "b"], adapter=_INT
    )
    assert after == {"a": 5}
