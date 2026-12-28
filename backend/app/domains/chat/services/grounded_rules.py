"""Grounding rules shared by the chat pipeline and agent final answers (R13-04).

The chat pipeline's Generate and Verify stages and the agent ``tool_loop`` final answer
(``grounded_generation``) apply the same decisions through these pure functions:

- ``normalize_generated_answer``: an empty answer, the not-found text, or the model's own
  not-found flag is a not-found answer;
- ``resolve_grounded_verification_controls``: whether the grounded-answer verifier runs, in
  which mode, and with which threshold (RAG profile, then an AI response policy that forces
  it on);
- ``apply_verifier_result``: what a verifier result does to the answer (claims removed,
  strict-mode refusal on weak or conflicting support, or when there is no verdict);
- ``post_check_answer``: the AI response policy post-generation check and its disclaimer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.core.config import settings
from app.domains.ai_response_policy.services.policy_engine import (
    AiResponsePolicyEngine,
    EffectivePolicy,
    PolicyEvaluationResult,
)
from app.domains.chat.services.grounded_answer_verifier import GroundedVerifierResult
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig

DEFAULT_VERIFICATION_THRESHOLD = 0.7


def normalize_generated_answer(
    answer: str, *, model_not_found: bool, not_found_answer: str
) -> tuple[str, bool]:
    """The answer and whether it is a not-found answer."""
    if model_not_found or not answer.strip() or answer.strip() == not_found_answer:
        return not_found_answer, True
    return answer, False


def resolve_grounded_verification_controls(
    *,
    effective_policy: Any,
    rag_profile: RagProfileConfig | None,
    system_enabled: bool | None = None,
) -> tuple[bool, str, float]:
    """Resolve grounded-verification activation and strictness.

    Collection/org policy can elevate verification for sensitive workspaces.
    When no policy override is set, fall back to the RAG profile config.
    ``system_enabled`` is the organisation-resolved flag (0.9.0 stage gate); ``None``
    reads the environment setting.
    """
    enabled = (
        settings.feature_enable_grounded_answer_verification
        if system_enabled is None
        else system_enabled
    )
    mode: str = "standard"
    threshold = DEFAULT_VERIFICATION_THRESHOLD

    if rag_profile is not None:
        enabled = rag_profile.grounded_answer_verification_enabled
        mode = rag_profile.grounded_answer_verification_mode
        threshold = rag_profile.grounded_answer_verification_threshold

    policy_mode = getattr(effective_policy, "grounded_verification_mode", "off")
    if policy_mode != "off":
        enabled = True
        mode = policy_mode
        policy_threshold = getattr(effective_policy, "grounded_verification_threshold", None)
        if policy_threshold is not None:
            threshold = policy_threshold

    return enabled, mode, threshold


@dataclass(frozen=True)
class VerifierOutcome:
    """The answer after a verifier result."""

    answer: str
    not_found: bool
    verification_failed: bool


def apply_verifier_result(
    result: GroundedVerifierResult, *, mode: str, threshold: float, not_found_answer: str
) -> VerifierOutcome:
    """Unsupported claims are already removed from ``final_answer``; strict mode refuses weak
    or conflicting support. Without a verdict (``failure``) strict mode refuses too, as it does
    when the verify budget runs out; standard mode keeps the unverified answer."""
    if not result.applied:
        refused = mode == "strict" and result.failure is not None
        return VerifierOutcome(
            answer=not_found_answer if refused else result.final_answer,
            not_found=refused,
            verification_failed=refused,
        )
    answer = result.final_answer
    not_found = False
    failed = False
    if not answer.strip():
        not_found = failed = True
    elif mode == "strict" and result.verification_score < threshold:
        not_found = failed = True
    elif mode == "strict" and result.conflicting_claim_count > 0:
        # Conflicting sources in strict mode: refuse rather than show contradicted content.
        not_found = failed = True
    elif result.unsupported_claim_count > 0 or result.conflicting_claim_count > 0:
        failed = True
    if not_found:
        answer = not_found_answer
    return VerifierOutcome(answer=answer, not_found=not_found, verification_failed=failed)


@dataclass(frozen=True)
class PolicyPostCheck:
    """The answer after the AI response policy post-generation check."""

    answer: str
    not_found: bool
    blocked: bool
    result: PolicyEvaluationResult


def post_check_answer(
    engine: AiResponsePolicyEngine,
    policy: EffectivePolicy,
    *,
    answer: str,
    not_found: bool,
    confidence_score: float | None,
    citation_count: int,
    stale_source_count: int,
    not_found_answer: str,
    current: PolicyEvaluationResult | None = None,
    evaluate: bool = True,
) -> PolicyPostCheck:
    """Evaluate the post-generation rules (``evaluate``; off when the question was already
    refused), then add the policy's disclaimer to an answer that is not a refusal. A blocked
    answer becomes the policy's refusal message; its citations must be dropped."""
    result = current if current is not None else PolicyEvaluationResult()
    blocked = False
    if evaluate:
        post = engine.evaluate_post_generation(
            confidence_score=confidence_score,
            citation_count=citation_count,
            stale_source_count=stale_source_count,
            not_found=not_found,
            effective_policy=policy,
        )
        if post.blocked:
            result = post
            answer = post.refusal_message or not_found_answer
            not_found = blocked = True
        elif post.warned:
            result = post
    if not not_found and policy.source != "none":
        answer = engine.apply_disclaimer(answer, result)
    return PolicyPostCheck(answer=answer, not_found=not_found, blocked=blocked, result=result)
