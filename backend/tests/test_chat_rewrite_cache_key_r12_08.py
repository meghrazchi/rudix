"""Rewrite cache key material and miss accounting (1.2.0, R12-08 review fixes)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from chat_b2_support import install_fake_redis

from app.core.config import settings
from app.domains.ai.profile.schemas import ProfileSource, ResolvedTaskProfile, TaskType
from app.domains.chat.services import query_rewrite_cache
from app.domains.chat.services.query_rewrite_cache import rewrite_cached
from app.domains.chat.services.query_rewriting_service import (
    QueryRewritingResult,
    QueryRewritingService,
)

pytestmark = [pytest.mark.asyncio]


class _Rewriter:
    def __init__(self, default_max: int | None = None) -> None:
        self.calls = 0
        if default_max is not None:
            self.default_max_sub_queries = default_max

    async def rewrite(self, question: str, **_kwargs: Any) -> QueryRewritingResult:
        self.calls += 1
        return QueryRewritingResult(
            original_query=question,
            primary_query=f"{question} rewritten",
            strategy="rewrite",
            rewriting_applied=True,
            provider_key="openai",
            model_name="gpt-test",
            from_model=True,
        )


def _profile(temperature: float | None) -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=TaskType.chat,
        provider_type="openai",
        base_model="gpt-test",
        temperature=temperature,
        json_mode=True,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )


async def _call(
    service: _Rewriter,
    org: Any,
    *,
    max_sub_queries: int | None = None,
    profile: ResolvedTaskProfile | None = None,
) -> QueryRewritingResult:
    return await rewrite_cached(
        service,
        organization_id=org,
        question="What is PTO?",
        profile_rewriting_enabled=True,
        profile_decomposition_enabled=True,
        max_sub_queries=max_sub_queries,
        resolved_profile=profile,
    )


def test_service_exposes_its_default_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "query_rewriting_max_sub_queries", 4)
    assert QueryRewritingService().default_max_sub_queries == 4
    assert QueryRewritingService(max_sub_queries=2).default_max_sub_queries == 2


async def test_effective_cap_and_profile_are_part_of_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    org = uuid4()

    # The service default fills a missing cap: a different default never reuses a rewrite.
    two, three = _Rewriter(default_max=2), _Rewriter(default_max=3)
    await _call(two, org)
    assert (await _call(three, org)).cache_hit is False
    assert (await _call(_Rewriter(default_max=2), org)).cache_hit is True
    # An explicit cap equal to the default resolves to the same key.
    assert (await _call(_Rewriter(), org, max_sub_queries=2)).cache_hit is True
    # A rewriter without a default falls back to the deployment setting.
    monkeypatch.setattr(settings, "query_rewriting_max_sub_queries", 3)
    assert (await _call(_Rewriter(), org)).cache_hit is True
    monkeypatch.setattr(settings, "query_rewriting_max_sub_queries", 5)
    assert (await _call(_Rewriter(), org)).cache_hit is False

    # A profile sampling change misses; the same profile hits.
    await _call(_Rewriter(), org, profile=_profile(0.0))
    assert (await _call(_Rewriter(), org, profile=_profile(0.7))).cache_hit is False
    assert (await _call(_Rewriter(), org, profile=_profile(0.0))).cache_hit is True


async def test_unavailable_cache_is_not_counted_as_a_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "cache_enabled", False)
    counted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        query_rewrite_cache, "record_chat_result_cache", lambda c, r: counted.append((c, r))
    )
    service = _Rewriter()

    result = await _call(service, uuid4())

    assert service.calls == 1 and result.cache_hit is False
    assert counted == []
