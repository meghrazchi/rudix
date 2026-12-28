"""The accuracy smoke set against a provider that enforces ``max_tokens``.

The gate (``test_accuracy_smoke.py``) uses a fake that ignores the output cap, like some
self-hosted servers. Hosted providers cut the output there. This check runs the same questions
with such a provider: evidence for ``docs/roadmap/TOKEN_EFFICIENCY_PLAN.md``, not a gate, and
offline with a rule-based model, so it shows what the pipeline does, not answer quality.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from token_accounting_support import encode

from app.auth.token_codec import create_app_access_token
from app.core import token_profile
from app.core.config import settings
from app.domains.ai.providers import factory as provider_factory_module
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.quality_gates.services.quality_gate_service import evaluate_gate
from app.interfaces.http import chat as chat_api
from tests.accuracy_smoke_support import (
    DeterministicLLM,
    FakeChatProvider,
    FakeProviderFactory,
    compute_summaries,
    load_smoke_thresholds,
)
from tests.test_accuracy_smoke import (
    FIXTURES,
    SmokeHarness,
    _ask,
    _make_org_and_user,
    _seed_document,
    smoke_harness,  # noqa: F401  (fixture)
)

RunSmoke = Callable[..., Awaitable[dict[str, Any]]]


class CappedChatProvider(FakeChatProvider):
    """The gate's model behind a provider that stops the output at ``max_tokens``."""

    def __init__(self, llm: DeterministicLLM) -> None:
        super().__init__(llm)
        self.cut_calls = 0

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        response = await super().complete(request)
        tokens = encode(response.content or "")
        if request.max_tokens is None or len(tokens) <= request.max_tokens:
            return response
        self.cut_calls += 1
        content = (response.content or "")[: request.max_tokens * 4]
        while len(encode(content)) > request.max_tokens:
            content = content[:-1]
        return replace(response, content=content, stop_reason="max_tokens")


class CappedProviderFactory(FakeProviderFactory):
    def __init__(self, llm: DeterministicLLM, dimensions: int) -> None:
        super().__init__(llm, dimensions)
        self.capped = CappedChatProvider(llm)

    def get_chat_provider(self, provider_key: str | None = None) -> CappedChatProvider:
        return self.capped


@pytest.fixture
def run_smoke(
    smoke_harness: SmokeHarness,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> RunSmoke:
    async def run(*, capped: bool, profile: str = "standard", **switches: bool) -> dict[str, Any]:
        # The test environment sets every setting explicitly, which holds a profile back. Only
        # the lean prompt stays held back: the gate's rule-based model cannot read its layout.
        held_back = frozenset({"chat_lean_prompt_enabled", *switches})
        monkeypatch.setattr(token_profile, "explicit_settings", lambda: held_back)
        monkeypatch.setattr(settings, "token_profile", profile)
        for name, value in switches.items():
            monkeypatch.setattr(settings, name, value)
        factory = CappedProviderFactory(smoke_harness.llm, settings.qdrant_vector_size)
        if capped:
            monkeypatch.setattr(chat_api._rerank_service, "_provider_factory", factory)
            default = provider_factory_module.default_provider_factory
            monkeypatch.setattr(default, "get_chat_provider", factory.get_chat_provider)
        org, user = await _make_org_and_user(db_session, slug="smoke-capped")
        chunk_files: dict[str, str] = {}
        for filename in FIXTURES.primary_documents:
            chunk_files |= await _seed_document(
                db_session, smoke_harness.qdrant, org=org, user=user, filename=filename
            )
        token = create_app_access_token(
            subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
        )
        outcomes = [
            await _ask(
                smoke_harness,
                question=question,
                token=token,
                org_id=str(org.id),
                chunk_files=chunk_files,
            )
            for question in FIXTURES.questions
        ]
        summary, safety = compute_summaries(outcomes, canary=FIXTURES.canary)
        _verdict, _passed, failed = evaluate_gate(load_smoke_thresholds(), summary, safety)
        report = {
            **summary,
            "failed": [check.metric for check in failed],
            "wrong_refusals": sum(
                o.not_found and not o.question.expected_not_found for o in outcomes
            ),
            "questions": len(outcomes),
            "rerank_calls": smoke_harness.llm.rerank_prompt_count,
            "cut_calls": factory.capped.cut_calls,
        }
        print(f"\ncapped={capped} {profile} {switches}: {report}")
        return report

    return run


async def test_a_provider_that_ignores_the_cap_keeps_the_rerank(run_smoke: RunSmoke) -> None:
    report = await run_smoke(capped=False)
    assert report["rerank_calls"] == 23 and report["cut_calls"] == 0
    assert report["failed"] == [] and report["wrong_refusals"] == 0


SKIP = {"rerank_skip_impossible_output_enabled": True}
COMPACT = {"rerank_compact_prompt_enabled": True}


async def test_the_default_rerank_is_lost_to_the_output_cap(run_smoke: RunSmoke) -> None:
    """The rerank answer is cut and rejected: vector order, three wrong refusals.

    Only the first question pays for it; the reranker remembers the cut for the others.
    """
    report = await run_smoke(capped=True)
    assert report["cut_calls"] == report["rerank_calls"] == 1
    assert report["failed"] == ["not_found_rate_max"] and report["wrong_refusals"] == 3


# 24 complete chat requests (about 1.5 s in all, evenly spread, 2300 statements): every
# question counts in the rates, and a starved machine once needed over a minute for them.
@pytest.mark.timeout(300)
@pytest.mark.parametrize("capped", [False, True])
async def test_the_skip_gives_the_same_result_without_the_calls(
    run_smoke: RunSmoke, capped: bool
) -> None:
    """Same result as the default behind the cap; a loss where the cap is ignored."""
    report = await run_smoke(capped=capped, **SKIP)
    assert report["rerank_calls"] == 0
    assert report["failed"] == ["not_found_rate_max"] and report["wrong_refusals"] == 3


@pytest.mark.parametrize("capped", [False, True])
async def test_the_compact_prompt_repairs_the_rerank(run_smoke: RunSmoke, capped: bool) -> None:
    report = await run_smoke(capped=capped, **COMPACT)
    assert report["rerank_calls"] == 23 and report["cut_calls"] == 0
    assert report["failed"] == [] and report["wrong_refusals"] == 0


@pytest.mark.parametrize("capped", [False, True])
@pytest.mark.parametrize("profile", ["balanced", "economy"])
async def test_the_profiles_need_the_compact_prompt_to_rerank(
    run_smoke: RunSmoke, profile: str, capped: bool
) -> None:
    """The profiles skip the call: the same loss as the default behind a cap."""
    report = await run_smoke(capped=capped, profile=profile)
    assert report["rerank_calls"] == 0 and report["wrong_refusals"] == 3


@pytest.mark.parametrize("profile", ["balanced", "economy"])
async def test_a_profile_with_the_compact_prompt_passes(run_smoke: RunSmoke, profile: str) -> None:
    report = await run_smoke(capped=True, profile=profile, **COMPACT)
    assert report["failed"] == [] and report["wrong_refusals"] == 0
