"""Grounding rules shared by the chat pipeline and agent final answers (R13-04)."""

from __future__ import annotations

from app.domains.ai_response_policy.services.policy_engine import (
    AiResponsePolicyEngine,
    EffectivePolicy,
    PolicyEvaluationResult,
)
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.chat.services.grounded_rules import (
    apply_verifier_result,
    normalize_generated_answer,
    post_check_answer,
    resolve_grounded_verification_controls,
)
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig

NOT_FOUND = "Not found."


def _verifier(
    answer: str = "Supported answer.",
    *,
    score: float = 1.0,
    unsupported: int = 0,
    conflicting: int = 0,
) -> GroundedVerifierResult:
    return GroundedVerifierResult(
        applied=True,
        verdict="supported",
        verification_score=score,
        claim_count=1,
        supported_claim_count=1,
        partially_supported_claim_count=0,
        unsupported_claim_count=unsupported,
        unverifiable_claim_count=0,
        conflicting_claim_count=conflicting,
        final_answer=answer,
    )


def test_normalize_keeps_an_answer_and_refuses_empty_or_flagged_ones() -> None:
    assert normalize_generated_answer(
        "Answer", model_not_found=False, not_found_answer=NOT_FOUND
    ) == ("Answer", False)
    assert normalize_generated_answer("Answer", model_not_found=True, not_found_answer=NOT_FOUND)[1]
    assert normalize_generated_answer("  ", model_not_found=False, not_found_answer=NOT_FOUND)[1]
    assert normalize_generated_answer(
        f" {NOT_FOUND} ", model_not_found=False, not_found_answer=NOT_FOUND
    ) == (NOT_FOUND, True)


def test_verifier_result_keeps_supported_answers() -> None:
    outcome = apply_verifier_result(
        _verifier(), mode="strict", threshold=0.7, not_found_answer=NOT_FOUND
    )
    assert (outcome.answer, outcome.not_found, outcome.verification_failed) == (
        "Supported answer.",
        False,
        False,
    )


def test_verifier_result_removed_claims_mark_failure_in_standard_mode() -> None:
    outcome = apply_verifier_result(
        _verifier("Kept claim.", unsupported=1, score=0.5),
        mode="standard",
        threshold=0.7,
        not_found_answer=NOT_FOUND,
    )
    assert outcome.answer == "Kept claim."
    assert not outcome.not_found
    assert outcome.verification_failed


def test_verifier_result_refuses_empty_weak_and_conflicting_answers() -> None:
    for result, mode in (
        (_verifier(""), "standard"),
        (_verifier(score=0.2), "strict"),
        (_verifier(conflicting=1), "strict"),
    ):
        outcome = apply_verifier_result(
            result, mode=mode, threshold=0.7, not_found_answer=NOT_FOUND
        )
        assert outcome.answer == NOT_FOUND
        assert outcome.not_found and outcome.verification_failed
    standard_conflict = apply_verifier_result(
        _verifier(conflicting=1), mode="standard", threshold=0.7, not_found_answer=NOT_FOUND
    )
    assert standard_conflict.verification_failed and not standard_conflict.not_found


def _policy(**kwargs: object) -> EffectivePolicy:
    return EffectivePolicy(policy_id="p1", source="org", **kwargs)  # type: ignore[arg-type]


def test_post_check_blocks_an_answer_without_enough_sources() -> None:
    check = post_check_answer(
        AiResponsePolicyEngine(),
        _policy(citation_mode="required", refusal_message="Refused by policy."),
        answer="An answer.",
        not_found=False,
        confidence_score=0.9,
        citation_count=0,
        stale_source_count=0,
        not_found_answer=NOT_FOUND,
    )
    assert check.blocked and check.not_found
    assert check.answer == "Refused by policy."
    assert check.result.blocked


def test_post_check_warns_and_adds_the_disclaimer() -> None:
    check = post_check_answer(
        AiResponsePolicyEngine(),
        _policy(
            min_confidence_threshold=0.9,
            no_answer_behavior="warn",
            disclaimer_text="Check sources.",
        ),
        answer="An answer.",
        not_found=False,
        confidence_score=0.1,
        citation_count=1,
        stale_source_count=0,
        not_found_answer=NOT_FOUND,
    )
    assert not check.blocked
    assert check.answer.startswith("Check sources.")


def test_post_check_without_evaluation_keeps_the_current_result() -> None:
    current = PolicyEvaluationResult(warned=True)
    check = post_check_answer(
        AiResponsePolicyEngine(),
        EffectivePolicy(policy_id=None, source="none"),
        answer="An answer.",
        not_found=False,
        confidence_score=None,
        citation_count=0,
        stale_source_count=0,
        not_found_answer=NOT_FOUND,
        current=current,
        evaluate=False,
    )
    assert check.result is current
    assert check.answer == "An answer."


def test_verification_controls_profile_then_policy() -> None:
    profile = RagProfileConfig(
        grounded_answer_verification_enabled=True,
        grounded_answer_verification_mode="standard",
        grounded_answer_verification_threshold=0.5,
    )
    assert resolve_grounded_verification_controls(
        effective_policy=None, rag_profile=profile, system_enabled=False
    ) == (True, "standard", 0.5)
    forced = _policy(grounded_verification_mode="strict", grounded_verification_threshold=0.9)
    assert resolve_grounded_verification_controls(
        effective_policy=forced, rag_profile=None, system_enabled=False
    ) == (True, "strict", 0.9)
    assert resolve_grounded_verification_controls(
        effective_policy=_policy(grounded_verification_mode="standard"), rag_profile=None
    )[1:] == ("standard", 0.7)
