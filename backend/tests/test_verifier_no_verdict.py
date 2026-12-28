"""A helper call without a usable result is never read as a good result.

The verifier's output repeats the answer and lists every claim, so an output limit can cut it.
A cut, invalid, or failed verdict withholds the answer in strict mode; standard mode keeps the
answer and records the degraded verification. The same holds for the source comparison.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from agent_tool_loop_grounding_support import _Llm, _llm_result, _registry, _runtime, _Verifier
from agent_tool_loop_support import (
    ScriptedProvider,
    final,
    loop_request,
    loop_subjects,  # noqa: F401  (fixture)
    principal,
    tool_calls,
    tool_loop_mode,  # noqa: F401  (fixture)
)
from chat_b2_support import B2World, install_fake_redis, make_world, run_pipeline
from chat_golden_providers import RecordingChatProvider, prompt_kind
from chat_golden_support import SeedDoc
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_deadline import TEXT_A, TEXT_B, _records, _strict_policy, _trust_records

from app.application.chat.pipeline.context import NOT_FOUND_ANSWER
from app.core.config import settings
from app.domains.agents.services import tool_loop_finish
from app.domains.ai.providers.errors import InvalidProviderResponseError
from app.domains.ai.providers.protocols import ChatCompletionRequest, ChatCompletionResponse
from app.domains.chat.services.aux_llm import complete_output, output_was_cut
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult

pytestmark = [pytest.mark.asyncio]

PRIVATE = "PRIVATE-DOCUMENT-SENTENCE"


class CutProvider(RecordingChatProvider):
    """Stops the output of one prompt kind at its token limit; what is left still parses."""

    def __init__(self, cut_kind: str = "", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.cut_kind = cut_kind

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        response = await super().complete(request)
        if prompt_kind(request.prompt) != self.cut_kind:
            return response
        return replace(response, stop_reason="max_tokens")


def _invalid(_prompt: str) -> str:
    return json.dumps({"revised_answer": PRIVATE, "claims": PRIVATE})


# How the helper call fails, and the code the verifier gives for it.
FAILURES = {
    "output_truncated": lambda kind: CutProvider(kind),
    "invalid_output": lambda kind: CutProvider(responders={kind: _invalid}),
    "call_failed": lambda kind: CutProvider(fail_kinds=frozenset({kind})),
}


async def _world(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, failure: str, kind: str
) -> B2World:
    install_fake_redis(monkeypatch)
    docs = [SeedDoc("nv-a", TEXT_A, 0.93), SeedDoc("nv-b", TEXT_B, 0.88)]
    return await make_world(db, monkeypatch, docs=docs, provider=FAILURES[failure](kind))


@pytest.mark.parametrize("failure", FAILURES)
async def test_strict_mode_withholds_an_answer_without_a_verdict(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    world = await _world(db_session, monkeypatch, failure, "verifier")
    await _strict_policy(db_session, world)

    ctx = await run_pipeline(db_session, world.principal)

    result = ctx.verification.grounded_verifier_result
    assert result is not None and not result.applied and result.failure == failure
    assert ctx.generation.answer == NOT_FOUND_ANSWER and ctx.generation.not_found
    assert ctx.verification.verification_failed
    assert _records(ctx) == _trust_records(ctx) == [("verify", "error", "answer_withheld")]
    assert ctx.persist.assistant_message is not None
    assert ctx.persist.assistant_message.content == NOT_FOUND_ANSWER


@pytest.mark.parametrize("failure", FAILURES)
async def test_standard_mode_keeps_the_answer_and_records_it(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_grounded_answer_verification", True)
    world = await _world(db_session, monkeypatch, failure, "verifier")

    with caplog.at_level(logging.WARNING):
        ctx = await run_pipeline(db_session, world.principal)

    assert not ctx.generation.not_found and ctx.generation.answer != NOT_FOUND_ANSWER
    assert not ctx.verification.verification_failed
    assert _records(ctx) == _trust_records(ctx) == [("verify", "error", "skipped")]
    assert PRIVATE not in caplog.text
    # An unverified answer is not reused: the same question is answered again.
    await run_pipeline(db_session, world.principal)
    assert world.calls("answer") == 2


@pytest.mark.parametrize("failure", FAILURES)
async def test_a_failed_source_comparison_is_recorded(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_conflict_detection", True)
    world = await _world(db_session, monkeypatch, failure, "conflict")

    with caplog.at_level(logging.WARNING):
        ctx = await run_pipeline(db_session, world.principal)

    assert _records(ctx) == _trust_records(ctx) == [("conflict", "error", "skipped")]
    assert ctx.retrieval.conflict_detection_applied is False
    assert not ctx.generation.not_found
    assert PRIVATE not in caplog.text


class _NoVerdict(_Verifier):
    async def verify(self, **arguments: Any) -> GroundedVerifierResult:
        result = await super().verify(**arguments)
        return replace(result, applied=False, failure="output_truncated")


@pytest.mark.usefixtures("tool_loop_mode")
@pytest.mark.parametrize("mode", ["strict", "standard"])
async def test_the_agent_final_answer_follows_the_same_rule(
    db_session: AsyncSession,
    subjects: tuple[UUID, UUID, UUID],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(tool_loop_finish, "log_agent_event", lambda **event: events.append(event))
    policy = SimpleNamespace(
        id="policy-1",
        is_active=True,
        citation_mode="recommended",
        min_confidence_threshold=None,
        no_answer_behavior="warn",
        grounded_verification_mode=mode,
        grounded_verification_threshold=None,
        stale_source_behavior="warn",
        blocked_topics_json=[],
        allowed_topics_json=None,
        min_sources_required=1,
        disclaimer_text=None,
        disclaimer_position="prepend",
        refusal_message="Refused by policy.",
    )
    org, user, _ = subjects
    provider = ScriptedProvider([tool_calls(("answer_from_context", {"question": "q"})), final()])
    verifier = _NoVerdict("Two days a week.", unsupported=0)
    runtime = _runtime(
        provider, _registry(), _Llm(_llm_result("x")), verifier=verifier, policy=policy
    )

    result = await runtime.execute(
        session=db_session, principal=principal(user, org), request=loop_request(), request_id=None
    )

    assert verifier.calls == 1
    assert result.outcome is not None
    assert result.outcome.not_found is (mode == "strict")
    assert ("Two days a week." in result.outcome.answer) is (mode == "standard")
    assert [event["verification_degraded"] for event in events] == ["output_truncated"]


async def test_a_cut_output_is_refused_even_when_it_parses() -> None:
    whole = ChatCompletionResponse(
        content="{}", model="m", prompt_tokens=1, completion_tokens=1, total_tokens=2, latency_ms=1
    )
    assert complete_output(whole) == "{}" and not output_was_cut(whole)
    assert complete_output(replace(whole, content="")) == ""
    cut = replace(whole, stop_reason="max_tokens")
    assert output_was_cut(cut)
    with pytest.raises(InvalidProviderResponseError):
        complete_output(cut)
