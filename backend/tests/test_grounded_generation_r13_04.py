"""Grounded generation and verification over a fixed chunk set (R13-04)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from app.domains.ai_response_policy.services.policy_engine import EffectivePolicy
from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.chat.services.grounded_generation import (
    REASON_MODEL_NOT_FOUND,
    REASON_NO_CONTEXT,
    REASON_NO_VALID_CITATIONS,
    REASON_POLICY_BLOCKED,
    REASON_VERIFICATION_FAILED,
    GroundedAnswerGenerator,
    GroundedAnswerRequest,
    GroundedChunk,
    VerificationControls,
)
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.sentence_sources import SourceRange
from app.domains.chat.services.source_markers import SourceMark

NOT_FOUND = "I could not find this information in the accessible document context."
DOC = "11111111-1111-1111-1111-111111111111"
CHUNK = "22222222-2222-2222-2222-222222222222"
FAKE_CHUNK = "99999999-9999-9999-9999-999999999999"
SENTINEL = "PRIVATE-CHUNK-TEXT-SENTINEL"


def _chunk() -> GroundedChunk:
    return GroundedChunk(
        document_id=DOC,
        chunk_id=CHUNK,
        filename="Policy.pdf",
        page_number=2,
        text=f"Remote work is allowed two days a week. {SENTINEL}",
        similarity_score=0.82,
        rerank_score=0.9,
        rerank_rank=1,
    )


def _llm_result(answer: str, *, chunk_id: str = CHUNK, not_found: bool = False) -> LLMAnswerResult:
    return LLMAnswerResult(
        answer=answer,
        not_found=not_found,
        citations=[ParsedCitation(document_id=DOC, chunk_id=chunk_id, filename="Policy.pdf")],
        model_name="gpt-test",
        prompt_tokens=120,
        completion_tokens=30,
        total_tokens=150,
        approximate_cost_usd=Decimal("0.002"),
        latency_ms=5,
        retry_count=0,
        used_fallback_parser=False,
    )


class _Llm:
    def __init__(self, result: LLMAnswerResult) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def generate_answer(self, **kwargs: Any) -> LLMAnswerResult:
        self.calls.append(kwargs)
        return self.result


class _Verifier:
    def __init__(self, result: GroundedVerifierResult) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    async def verify(self, **kwargs: Any) -> GroundedVerifierResult:
        self.calls.append(kwargs)
        return self.result


def _verdict(
    answer: str, *, applied: bool = True, score: float = 1.0, unsupported: int = 0
) -> GroundedVerifierResult:
    return GroundedVerifierResult(
        applied=applied,
        verdict="supported" if not unsupported else "partially_supported",
        verification_score=score,
        claim_count=2,
        supported_claim_count=2 - unsupported,
        partially_supported_claim_count=0,
        unsupported_claim_count=unsupported,
        unverifiable_claim_count=0,
        aggregate_support_score=score,
        final_answer=answer,
        usage=AuxCallUsage(provider_key="openai", model_name="helper", prompt_tokens=40),
    )


def _generator(llm: _Llm, verifier: _Verifier | None = None) -> GroundedAnswerGenerator:
    return GroundedAnswerGenerator(
        llm_service=llm,  # type: ignore[arg-type]
        grounded_verifier=verifier,  # type: ignore[arg-type]
    )


def _request(**kwargs: Any) -> GroundedAnswerRequest:
    defaults: dict[str, Any] = {
        "question": "How many remote days are allowed?",
        "chunks": [_chunk()],
        "not_found_answer": NOT_FOUND,
    }
    defaults.update(kwargs)
    return GroundedAnswerRequest(**defaults)


@pytest.mark.asyncio
async def test_answer_with_a_valid_citation_is_kept() -> None:
    llm = _Llm(_llm_result("Two days a week."))
    result = await _generator(llm).generate(_request(repair_profile=None))
    assert not result.not_found and result.reason is None
    assert result.answer == "Two days a week."
    assert [citation.chunk_id for citation in result.citations] == [CHUNK]
    assert result.confidence.score > 0
    assert result.llm_result is llm.result
    # The chunk text reaches the prompt inside the untrusted boundary, never the answer.
    assert SENTINEL in llm.calls[0]["prompt"]
    assert "repair_profile" not in llm.calls[0]
    assert SENTINEL not in result.answer


@pytest.mark.asyncio
async def test_repair_profile_is_passed_to_the_generation() -> None:
    llm = _Llm(_llm_result("Two days a week."))
    marker = object()
    await _generator(llm).generate(_request(repair_profile=marker))
    assert llm.calls[0]["repair_profile"] is marker


@pytest.mark.asyncio
async def test_fake_chunk_ids_are_rejected_and_the_answer_is_not_found() -> None:
    llm = _Llm(_llm_result("Answer from model memory.", chunk_id=FAKE_CHUNK))
    result = await _generator(llm).generate(_request())
    assert result.not_found
    assert result.reason == REASON_NO_VALID_CITATIONS
    assert result.answer == NOT_FOUND
    assert result.citations == []
    assert result.invalid_citation_count == 1


@pytest.mark.asyncio
async def test_without_the_citation_rule_the_fallback_citations_are_kept() -> None:
    llm = _Llm(_llm_result("Answer.", chunk_id=FAKE_CHUNK))
    result = await _generator(llm).generate(_request(require_model_citations=False))
    assert not result.not_found
    assert [citation.chunk_id for citation in result.citations] == [CHUNK]


@pytest.mark.asyncio
async def test_no_chunks_is_not_found_without_a_model_call() -> None:
    llm = _Llm(_llm_result("Unused."))
    generator = _generator(llm)
    result = await generator.generate(_request(chunks=[]))
    assert result.reason == REASON_NO_CONTEXT and result.not_found
    finalized = await generator.finalize(_request(chunks=[]), answer="x", model_citations=[])
    assert finalized.reason == REASON_NO_CONTEXT
    assert llm.calls == []


@pytest.mark.asyncio
async def test_model_not_found_is_preserved() -> None:
    llm = _Llm(_llm_result(NOT_FOUND, not_found=True))
    result = await _generator(llm).generate(_request())
    assert result.not_found and result.reason == REASON_MODEL_NOT_FOUND
    assert result.llm_result is llm.result


@pytest.mark.asyncio
async def test_verifier_removes_unsupported_claims() -> None:
    verifier = _Verifier(_verdict("Two days a week.", score=0.5, unsupported=1))
    llm = _Llm(_llm_result("Two days a week. Fridays are always free."))
    result = await _generator(llm, verifier).generate(
        _request(verification=VerificationControls(enabled=True, mode="standard", threshold=0.7))
    )
    assert result.answer == "Two days a week."
    assert not result.not_found and result.verification_failed
    assert result.aux_usage and result.aux_usage[0].model_name == "helper"
    assert verifier.calls[0]["mode"] == "standard"


@pytest.mark.asyncio
async def test_strict_verifier_refuses_weak_support() -> None:
    verifier = _Verifier(_verdict("Two days.", score=0.3, unsupported=1))
    llm = _Llm(_llm_result("Two days."))
    result = await _generator(llm, verifier).generate(
        _request(verification=VerificationControls(enabled=True, mode="strict", threshold=0.7))
    )
    assert result.not_found and result.reason == REASON_VERIFICATION_FAILED
    assert result.citations == [] and result.answer == NOT_FOUND


@pytest.mark.asyncio
async def test_supported_verdict_rescores_and_unapplied_verdict_changes_nothing() -> None:
    llm = _Llm(_llm_result("Two days a week."))
    controls = VerificationControls(enabled=True, mode="standard", threshold=0.7)
    supported = await _generator(llm, _Verifier(_verdict("Two days a week."))).generate(
        _request(verification=controls)
    )
    assert not supported.verification_failed
    unapplied_verdict = replace(_verdict("ignored", applied=False), usage=None)
    unapplied = await _generator(llm, _Verifier(unapplied_verdict)).generate(
        _request(verification=controls)
    )
    assert unapplied.answer == "Two days a week." and unapplied.aux_usage == []
    off = _Verifier(_verdict("ignored"))
    await _generator(llm, off).generate(_request(verification=replace(controls, enabled=False)))
    assert off.calls == []


@pytest.mark.asyncio
async def test_policy_post_check_blocks_and_drops_citations() -> None:
    llm = _Llm(_llm_result("Two days a week."))
    policy = EffectivePolicy(
        policy_id="p1", source="org", min_sources_required=3, refusal_message="Refused."
    )
    result = await _generator(llm).generate(_request(effective_policy=policy))
    assert result.not_found and result.reason == REASON_POLICY_BLOCKED
    assert result.answer == "Refused." and result.citations == []
    assert result.policy_result is not None and result.policy_result.blocked


@pytest.mark.asyncio
async def test_policy_warning_adds_the_disclaimer_to_an_allowed_answer() -> None:
    llm = _Llm(_llm_result("Two days a week."))
    policy = EffectivePolicy(
        policy_id="p1",
        source="org",
        min_confidence_threshold=0.99,
        disclaimer_text="Verify sources.",
    )
    result = await _generator(llm).generate(_request(effective_policy=policy))
    assert not result.not_found
    assert result.answer.startswith("Verify sources.")


@pytest.mark.asyncio
async def test_sentence_sources_follow_markers_and_verifier() -> None:
    marks = (SourceMark(16, (1,)), SourceMark(34, (1,)))
    llm = _Llm(
        replace(_llm_result("Two days a week. Fridays are free. Ask us."), source_marks=marks)
    )
    result = await _generator(llm).generate(_request())
    assert result.source_ranges == (
        SourceRange(0, 16, (CHUNK,)),
        SourceRange(17, 34, (CHUNK,)),
    )
    claim = SimpleNamespace(
        claim_text="Fridays are free.", support_status="unsupported", citation_indices=[]
    )
    verdict = replace(_verdict("Two days a week. Fridays are free."), claims=[claim])
    controls = VerificationControls(enabled=True, mode="standard", threshold=0.7)
    checked = await _generator(llm, _Verifier(verdict)).generate(_request(verification=controls))
    assert checked.source_ranges == (SourceRange(0, 16, (CHUNK,)),)
    # Without the marker prompt nothing is known.
    plain = await _generator(_Llm(_llm_result("Two days a week."))).generate(_request())
    assert plain.source_ranges is None


@pytest.mark.asyncio
async def test_a_marker_does_not_replace_a_valid_citation() -> None:
    llm_result = _llm_result("Two days a week.", chunk_id=FAKE_CHUNK)
    llm = _Llm(replace(llm_result, source_marks=(SourceMark(16, (1,)),)))
    result = await _generator(llm).generate(_request())
    assert result.not_found and result.reason == REASON_NO_VALID_CITATIONS
    assert result.source_ranges == ()
