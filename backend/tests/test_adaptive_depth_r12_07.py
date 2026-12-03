"""Adaptive pipeline depth (R12-07): question classifier, disagreement signal, decisions."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from app.application.chat.pipeline import adaptive_depth
from app.application.chat.pipeline.adaptive_depth import (
    RewritePlan,
    conflict_detection_should_run,
    pipeline_depth_record,
    plan_rewrite,
    question_complexity,
    verifier_should_run,
)
from app.application.chat.pipeline.depth_state import DepthState
from app.core.config import settings
from app.domains.ai_response_policy.services.policy_engine import EffectivePolicy
from app.domains.chat.schemas.pipeline_depth import PipelineDepthRecord
from app.domains.chat.schemas.trust_metadata import AnswerTrustMetadataResponse
from app.domains.chat.services.answer_planner_service import PlannerResult
from app.domains.chat.services.conflict_detection_service import ConflictDetectionChunk
from app.domains.chat.services.question_complexity import (
    classify_question,
    max_sub_queries_for,
)
from app.domains.chat.services.source_disagreement import detect_source_disagreement

# --- question classifier ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "level", "signals"),
    [
        ("What is the refund policy?", "simple", ()),
        ("", "simple", ()),
        ("Was ist die Kündigungsfrist?", "simple", ()),
        ("What does the GDPR Annex say?", "simple", ()),
        ("What about contractors?", "moderate", ("follow_up",)),
        ("It applies to whom?", "moderate", ("follow_up",)),
        ("What is the notice period and who approves it?", "moderate", ("conjunction",)),
        ("Notice period; approver", "moderate", ("conjunction",)),
        ("Travel rules as well as meal rules", "moderate", ("conjunction",)),
        (
            "How many vacation days do new employees in the sales team get in their first year?",
            "moderate",
            ("long",),
        ),
        ("Compare the travel policies", "complex", ("comparison",)),
        ("When is the deadline? Who signs?", "complex", ("multi_question",)),
        (
            " ".join(["word"] * 30),
            "complex",
            ("very_long",),
        ),
        (
            'What do "Annex B", ISO 27001 and SOC2 say about it, and what about NDA rules?',
            "complex",
            ("long", "entities", "conjunction", "follow_up"),
        ),
    ],
)
def test_classify_question(question: str, level: str, signals: tuple[str, ...]) -> None:
    result = classify_question(question)
    assert result.level == level
    assert result.signals == signals


def test_classifier_counts_entities_and_conjunctions_without_text() -> None:
    result = classify_question('Does "Annex B" cover ISO 27001 and the Berlin Office?')
    # Quoted phrase, digits, acronym, and capitalised words after the first token.
    assert result.entity_count >= 3
    assert result.conjunction_count == 1
    # Counts and names only: no question text in the result.
    assert "Annex" not in repr(result.signals)
    # A capital after a sentence end is not an entity.
    assert classify_question("Deadline? Who signs it").entity_count == 0


def test_simple_word_limit_is_configurable() -> None:
    assert classify_question("one two three four", simple_max_words=3).signals == ("long",)


def test_max_sub_queries_by_level() -> None:
    simple = classify_question("What is the refund policy?")
    moderate = classify_question("Refunds and returns")
    complex_ = classify_question("Compare refunds versus returns")
    assert max_sub_queries_for(simple, configured_max=4, moderate_max=2) == 0
    assert max_sub_queries_for(moderate, configured_max=4, moderate_max=2) == 2
    assert max_sub_queries_for(moderate, configured_max=1, moderate_max=2) == 1
    assert max_sub_queries_for(complex_, configured_max=4, moderate_max=2) == 4


# --- disagreement signal ---------------------------------------------------------------


def test_disagreement_needs_two_documents() -> None:
    signal = detect_source_disagreement("fee?", [("a", "fee 30"), ("a", "fee 45")])
    assert signal.detected is False and signal.document_count == 1


def test_disagreement_numbers_dates_and_negation() -> None:
    numbers = detect_source_disagreement(
        "What is the fee?", [("a", "The fee is 30 EUR."), ("b", "The fee is 45 EUR.")]
    )
    assert numbers.kinds == ("numbers",)
    dates = detect_source_disagreement(
        "When?", [("a", "Effective 2023-01-01."), ("b", "Effective 2024.")]
    )
    assert dates.kinds == ("dates",)
    negation = detect_source_disagreement(
        "Are refunds allowed?",
        [("a", "Refunds are not allowed."), ("b", "Refunds are allowed within 30 days.")],
    )
    assert negation.kinds == ("negation",)
    reverse = detect_source_disagreement(
        "Are refunds allowed?",
        [("a", "Refunds are allowed."), ("b", "Refunds are never allowed.")],
    )
    assert reverse.kinds == ("negation",)


def test_agreeing_sources_show_no_signal() -> None:
    same = detect_source_disagreement(
        "What is the fee?",
        [("a", "The fee is 30 EUR."), ("b", "The fee is 30 EUR per month."), ("c", "No.")],
    )
    assert same.detected is False and same.kinds == () and same.document_count == 3
    # A number without a preceding term, and negation of a term not in the question.
    unkeyed = detect_source_disagreement(
        "Is parking free?", [("a", "30 of 45"), ("b", "Smoking is not allowed. 12")]
    )
    assert unkeyed.detected is False


# --- decisions -------------------------------------------------------------------------


def _ctx(
    question: str = "What is the refund policy?",
    *,
    confidence: float = 0.9,
    policy_mode: str = "off",
    planner: PlannerResult | None = None,
    message_id: UUID | None = None,
    with_policy: bool = True,
) -> Any:
    steps: list[tuple[str, str, str | None]] = []

    async def emit_step(
        key: str, label: str, state: str, detail: str | None = None, *args: Any
    ) -> None:
        steps.append((key, state, detail))

    policy = (
        EffectivePolicy(policy_id=None, source="org", grounded_verification_mode=policy_mode)
        if with_policy
        else None
    )
    return SimpleNamespace(
        steps=steps,
        emit_step=emit_step,
        depth=DepthState(),
        # R12-09: the question retrieval uses (the standalone rewrite of a follow-up).
        question=question,
        ids=SimpleNamespace(assistant_message_id=message_id or uuid4()),
        request=SimpleNamespace(
            payload=SimpleNamespace(question=question),
            organization_id=uuid4(),
            user_id=uuid4(),
            request_id="req-1",
        ),
        config=SimpleNamespace(ai_effective_policy=policy, planner_result=planner),
        verification=SimpleNamespace(confidence_score=confidence),
    )


@pytest.fixture
def adaptive(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.setattr(settings, "chat_adaptive_rewrite_enabled", True)
    monkeypatch.setattr(settings, "chat_adaptive_verifier_enabled", True)
    monkeypatch.setattr(settings, "chat_adaptive_conflict_enabled", True)
    monkeypatch.setattr(settings, "chat_adaptive_verifier_sample_rate", 0.0)
    monkeypatch.setattr(settings, "chat_adaptive_verifier_confidence_threshold", 0.75)
    monkeypatch.setattr(settings, "chat_adaptive_moderate_max_sub_queries", 2)
    monkeypatch.setattr(settings, "query_rewriting_max_sub_queries", 4)
    return monkeypatch


def _chunks(*pairs: tuple[str, str]) -> list[ConflictDetectionChunk]:
    return [
        ConflictDetectionChunk(chunk_id=str(i), document_id=doc, text=text)
        for i, (doc, text) in enumerate(pairs)
    ]


@pytest.mark.asyncio
async def test_defaults_keep_every_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "chat_adaptive_rewrite_enabled",
        "chat_adaptive_verifier_enabled",
        "chat_adaptive_conflict_enabled",
    ):
        assert type(settings).model_fields[name].default is False
        monkeypatch.setattr(settings, name, False)
    ctx = _ctx()
    assert await plan_rewrite(ctx, None) == RewritePlan()
    assert await verifier_should_run(ctx, "standard") is True
    assert await conflict_detection_should_run(ctx, _chunks(("a", "x"), ("b", "y"))) is True
    assert pipeline_depth_record(ctx) is None
    assert ctx.steps == [] and ctx.depth.decisions == []


@pytest.mark.asyncio
async def test_simple_question_skips_rewrite(
    adaptive: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    recorded: list[tuple[str, str]] = []
    adaptive.setattr(
        adaptive_depth, "record_chat_stage_skipped", lambda s, r: recorded.append((s, r))
    )
    ctx = _ctx()
    assert await plan_rewrite(ctx, None) == RewritePlan(skip=True)
    assert ctx.steps == [
        ("rewriting_query", "skipped", "Simple question: searched with your wording")
    ]
    assert recorded == [("rewrite", "simple_question")]
    record = pipeline_depth_record(ctx)
    assert isinstance(record, PipelineDepthRecord)
    assert record.question_complexity == "simple"
    assert [(d.stage, d.decision, d.reason) for d in record.decisions] == [
        ("query_rewriting", "skipped", "simple_question")
    ]
    # The question text is never logged.
    assert "refund policy" not in caplog.text
    # With rewriting off in the profile, the skip is recorded on decomposition.
    sub_queries_only = _ctx()
    assert await plan_rewrite(sub_queries_only, None, rewriting_enabled=False) == RewritePlan(
        skip=True
    )
    assert [(d.stage, d.decision) for d in sub_queries_only.depth.decisions] == [
        ("query_decomposition", "skipped")
    ]


@pytest.mark.asyncio
async def test_moderate_question_caps_and_complex_keeps_configured(
    adaptive: pytest.MonkeyPatch,
) -> None:
    moderate = _ctx("Refunds and returns")
    assert await plan_rewrite(moderate, None) == RewritePlan(max_sub_queries=2)
    assert [(d.stage, d.decision, d.max_sub_queries) for d in moderate.depth.decisions] == [
        ("query_rewriting", "ran", 2),
        ("query_decomposition", "capped", 2),
    ]
    # A profile cap below the moderate cap is kept and nothing is recorded as capped.
    profile_capped = _ctx("Refunds and returns")
    assert await plan_rewrite(profile_capped, 1) == RewritePlan(max_sub_queries=1)
    assert [d.decision for d in profile_capped.depth.decisions] == ["ran"]
    # A profile with decomposition off has nothing to cap, so no capped record.
    no_decomposition = _ctx("Refunds and returns")
    assert await plan_rewrite(no_decomposition, None, decomposition_enabled=False) == RewritePlan(
        max_sub_queries=2
    )
    assert [d.stage for d in no_decomposition.depth.decisions] == ["query_rewriting"]
    # A profile with rewriting off records the decision on decomposition only.
    sub_queries_only = _ctx("Refunds and returns")
    assert await plan_rewrite(sub_queries_only, None, rewriting_enabled=False) == RewritePlan(
        max_sub_queries=2
    )
    assert [(d.stage, d.decision, d.max_sub_queries) for d in sub_queries_only.depth.decisions] == [
        ("query_decomposition", "capped", 2)
    ]
    uncapped = _ctx("Refunds and returns")
    assert await plan_rewrite(uncapped, 2, rewriting_enabled=False) == RewritePlan(
        max_sub_queries=2
    )
    assert [(d.stage, d.decision) for d in uncapped.depth.decisions] == [
        ("query_decomposition", "ran")
    ]
    complex_ = _ctx("Compare refunds versus returns")
    assert await plan_rewrite(complex_, None) == RewritePlan(max_sub_queries=4)
    assert [(d.reason, d.max_sub_queries) for d in complex_.depth.decisions] == [
        ("complex_question", 4)
    ]
    assert moderate.steps == [] and complex_.steps == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "mode", "reason"),
    [
        ({}, "strict", "strict_mode"),
        ({"policy_mode": "standard"}, "standard", "policy_required"),
        (
            {"planner": PlannerResult(strategy="policy_lookup", high_risk=True)},
            "standard",
            "high_risk_question",
        ),
        ({"confidence": 0.5}, "standard", "low_confidence"),
        ({"with_policy": False, "confidence": 0.5}, "standard", "low_confidence"),
    ],
)
async def test_verifier_runs_when_required(
    adaptive: pytest.MonkeyPatch, kwargs: dict[str, Any], mode: str, reason: str
) -> None:
    ctx = _ctx(**kwargs)
    assert await verifier_should_run(ctx, mode) is True
    assert [(d.stage, d.decision, d.reason) for d in ctx.depth.decisions] == [
        ("grounded_verification", "ran", reason)
    ]
    assert ctx.steps == []


@pytest.mark.asyncio
async def test_verifier_skips_confident_answer_and_samples(adaptive: pytest.MonkeyPatch) -> None:
    confident = _ctx(planner=PlannerResult(strategy="standard", high_risk=False))
    assert await verifier_should_run(confident, "standard") is False
    assert confident.steps == [
        ("verifying_claims", "skipped", "High confidence: claim check not needed")
    ]
    assert confident.depth.decisions[0].reason == "confident_answer"

    adaptive.setattr(settings, "chat_adaptive_verifier_sample_rate", 1.0)
    sampled = _ctx()
    assert await verifier_should_run(sampled, "standard") is True
    assert sampled.depth.decisions[0].reason == "sampled"


def test_sampling_is_deterministic_by_message_id() -> None:
    message_id = uuid4()
    first = adaptive_depth._sampled(_ctx(message_id=message_id), 0.5)
    assert all(adaptive_depth._sampled(_ctx(message_id=message_id), 0.5) is first for _ in range(5))
    assert adaptive_depth._sampled(_ctx(), 0.0) is False
    # Roughly the configured share of ids is sampled.
    hits = sum(adaptive_depth._sampled(_ctx(), 0.3) for _ in range(400))
    assert 60 < hits < 180


@pytest.mark.asyncio
async def test_conflict_decisions(adaptive: pytest.MonkeyPatch) -> None:
    agree = _chunks(("a", "Employees receive twenty days."), ("b", "Contractors get ten days."))
    strict = _ctx(policy_mode="strict")
    assert await conflict_detection_should_run(strict, agree) is True
    assert strict.depth.decisions[0].reason == "policy_required"

    planner = _ctx(planner=PlannerResult(strategy="comparison", high_risk=True))
    assert await conflict_detection_should_run(planner, agree) is True
    assert planner.depth.decisions[0].reason == "comparison_question"
    worded = _ctx("Compare the leave rules", planner=None)
    assert await conflict_detection_should_run(worded, agree) is True
    assert worded.depth.decisions[0].reason == "comparison_question"

    differ = _ctx("How many days?", with_policy=False)
    numbers = _chunks(("a", "Employees receive 20 days."), ("b", "Employees receive 15 days."))
    assert await conflict_detection_should_run(differ, numbers) is True
    decision = differ.depth.decisions[0]
    assert (decision.reason, decision.signals) == ("source_disagreement", ["numbers"])

    single = _ctx()
    assert await conflict_detection_should_run(single, _chunks(("a", "x"), ("a", "y"))) is True
    assert single.depth.decisions == [] and single.steps == []

    quiet = _ctx()
    assert await conflict_detection_should_run(quiet, agree) is False
    assert quiet.steps == [
        ("checking_conflicts", "skipped", "No disagreement found on numbers, dates, or negations")
    ]
    assert quiet.depth.decisions[0].reason == "no_source_disagreement"


def test_question_complexity_is_classified_once(adaptive: pytest.MonkeyPatch) -> None:
    ctx = _ctx("Refunds and returns")
    first = question_complexity(ctx)
    ctx.request.payload.question = "Compare A versus B"
    assert question_complexity(ctx) is first


def test_trust_metadata_field_is_additive() -> None:
    field = AnswerTrustMetadataResponse.model_fields["pipeline_depth"]
    assert field.default is None
    record = DepthState().to_record(classify_question("Refunds and returns"))
    assert record.model_dump() == {
        "question_complexity": "moderate",
        "complexity_signals": ["conjunction"],
        "decisions": [],
    }
