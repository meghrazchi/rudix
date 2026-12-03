"""Golden transcripts of adaptive pipeline depth (R12-07).

With the adaptive settings on, a simple question skips rewriting, a moderate one gets a
capped decomposition, a confident answer skips the verifier, and agreeing sources skip
conflict detection. Each skip is a ``skipped`` activity step and a ``pipeline_depth``
decision in trust metadata; the provider transcript shows which model calls were made.
The verifier sample rate is 0 so the transcripts do not depend on the message id.
"""

from __future__ import annotations

import pytest
from chat_golden_support import (
    GoldenWorld,
    SeedDoc,
    assert_matches_golden,
    golden_target,
    seed_documents,
)
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_golden_transcripts import (
    RUNS,
    TEXT_A,
    TEXT_B,
    ScenarioSpec,
    _answer_with_extra_claim,
    _conflicting,
    _decompose,
    _verifier_partial,
    run_golden,
)
from test_chat_query_api import chat_query_client  # noqa: F401  (pytest fixture re-export)

from app.core.config import settings
from app.models.enums import OrganizationRole
from app.models.rag_profile import RagProfile

MEMBER = OrganizationRole.member
MODERATE_QUESTION = "How much leave do employees and contractors get?"
DIGITS_A = "Employees receive 20 days of annual leave."
DIGITS_B = "Employees receive 15 days of annual leave."


def _two_docs(a_text: str = TEXT_A, b_text: str = TEXT_B) -> list[SeedDoc]:
    return [SeedDoc("a", a_text, 0.92), SeedDoc("b", b_text, 0.88)]


async def _rewrite_simple(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    mp.setattr(settings, "feature_enable_query_rewriting", True)
    mp.setattr(settings, "chat_adaptive_rewrite_enabled", True)
    await seed_documents(db, world, _two_docs())


async def _rewrite_moderate(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    mp.setattr(settings, "feature_enable_query_rewriting", True)
    mp.setattr(settings, "chat_adaptive_rewrite_enabled", True)
    await seed_documents(db, world, _two_docs())
    world.payload["question"] = MODERATE_QUESTION


async def _rewrite_profile(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    # The org RAG profile turns decomposition off: the moderate question still rewrites,
    # and no capped decision is recorded because there is nothing to decompose.
    await _rewrite_moderate(db, mp, world)
    profile = RagProfile(
        organization_id=world.organization.id,
        name="Golden adaptive",
        is_default=True,
        config={"query_decomposition_enabled": False, "query_rewriting_max_sub_queries": 3},
    )
    db.add(profile)
    await db.commit()
    world.label(profile.id, "rag_profile")


def _verifier(mp: pytest.MonkeyPatch, threshold: float) -> None:
    mp.setattr(settings, "feature_enable_grounded_answer_verification", True)
    mp.setattr(settings, "chat_adaptive_verifier_enabled", True)
    mp.setattr(settings, "chat_adaptive_verifier_confidence_threshold", threshold)
    mp.setattr(settings, "chat_adaptive_verifier_sample_rate", 0.0)


async def _verifier_confident(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    _verifier(mp, 0.0)
    await seed_documents(db, world, [SeedDoc("a", TEXT_A, 0.93)])


async def _verifier_low(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    _verifier(mp, 1.0)
    await seed_documents(db, world, [SeedDoc("a", TEXT_A, 0.93)])


async def _conflict_agree(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    mp.setattr(settings, "feature_enable_conflict_detection", True)
    mp.setattr(settings, "chat_adaptive_conflict_enabled", True)
    await seed_documents(db, world, _two_docs())


async def _conflict_numbers(db: AsyncSession, mp: pytest.MonkeyPatch, world: GoldenWorld) -> None:
    mp.setattr(settings, "feature_enable_conflict_detection", True)
    mp.setattr(settings, "chat_adaptive_conflict_enabled", True)
    await seed_documents(db, world, _two_docs(DIGITS_A, DIGITS_B))


SCENARIOS: dict[str, ScenarioSpec] = {
    "adaptive_rewrite_simple": (_rewrite_simple, MEMBER, {"rewrite": _decompose}, frozenset()),
    "adaptive_rewrite_moderate": (
        _rewrite_moderate,
        MEMBER,
        {"rewrite": _decompose},
        frozenset(),
    ),
    "adaptive_rewrite_profile": (
        _rewrite_profile,
        MEMBER,
        {"rewrite": _decompose},
        frozenset(),
    ),
    "adaptive_verifier_confident": (
        _verifier_confident,
        MEMBER,
        {"answer": _answer_with_extra_claim, "verifier": _verifier_partial},
        frozenset(),
    ),
    "adaptive_verifier_low_confidence": (
        _verifier_low,
        MEMBER,
        {"answer": _answer_with_extra_claim, "verifier": _verifier_partial},
        frozenset(),
    ),
    "adaptive_conflict_agree": (
        _conflict_agree,
        MEMBER,
        {"conflict": _conflicting},
        frozenset(),
    ),
    "adaptive_conflict_numbers": (
        _conflict_numbers,
        MEMBER,
        {"conflict": _conflicting},
        frozenset(),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("transport", RUNS)
@pytest.mark.parametrize("scenario", list(SCENARIOS))
async def test_chat_golden_adaptive_transcript(
    scenario: str,
    transport: str,
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transcript = await run_golden(
        SCENARIOS[scenario],
        transport,
        client=chat_query_client,
        db_session=db_session,
        monkeypatch=monkeypatch,
    )
    fixture_transport, allow_update = golden_target(transport)
    assert_matches_golden(scenario, fixture_transport, transcript, allow_update=allow_update)
