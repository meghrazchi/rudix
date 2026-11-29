"""Entity resolution: deterministic keys, candidate scoring branches, decision recording."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.domains.graph.services import entity_resolution_service as ers
from app.domains.graph.services.entity_resolution_service import (
    EntityResolutionCandidate,
    EntityResolutionInput,
    EntityResolutionService,
)

ORG = "org-1"


def _input(**kw: Any) -> EntityResolutionInput:
    base: dict[str, Any] = {
        "organization_id": ORG,
        "entity_type": "Person",
        "canonical_name": "Ada Lovelace",
    }
    base.update(kw)
    return EntityResolutionInput(**base)


def _cand(**kw: Any) -> EntityResolutionCandidate:
    base: dict[str, Any] = {
        "entity_id": uuid.uuid4(),
        "canonical_name": "Ada Lovelace",
        "normalized_name": "ada lovelace",
        "entity_type": "Person",
        "score": 0.0,
    }
    base.update(kw)
    return EntityResolutionCandidate(**base)


def test_normalize_strips_diacritics_punctuation_and_case() -> None:
    assert ers.normalize_entity_name("  Ádá,  LOVELACE!! ") == "ada lovelace"
    assert ers.normalize_source_id("DRIVE/ABC-1") == "drive abc 1"


def test_entity_key_is_deterministic_and_sensitive_to_every_part() -> None:
    base = {"organization_id": ORG, "entity_type": "Person", "canonical_name": "Ada"}
    plain = ers.entity_resolution_key(**base)
    assert plain == ers.entity_resolution_key(**{**base, "canonical_name": " ADA "})
    variants = {
        ers.entity_resolution_key(**base, source_external_id="X1"),
        ers.entity_resolution_key(**base, source_connector="drive"),
        ers.entity_resolution_key(**base, language="en"),
    }
    assert plain not in variants and len(variants) == 3


def test_alias_candidate_and_decision_keys() -> None:
    alias = ers.entity_alias_key(organization_id=ORG, entity_id="e", alias_name="A")
    assert alias == ers.entity_alias_key(organization_id=ORG, entity_id="e", alias_name="a")
    assert alias != ers.entity_alias_key(
        organization_id=ORG,
        entity_id="e",
        alias_name="A",
        source_document_id="d",
        chunk_id="c",
        source_external_id="x",
        source_connector="drive",
        language="en",
    )
    c1 = ers.resolution_candidate_key(organization_id=ORG, entity_type="P", normalized_name="a")
    c2 = ers.resolution_candidate_key(
        organization_id=ORG, entity_type="P", normalized_name="a", source_external_id="x"
    )
    assert c1 != c2
    d1 = ers.resolution_decision_key(
        organization_id=ORG,
        decision_kind="merge",
        target_entity_id="t",
        source_entity_ids=["b", "a"],
    )
    d2 = ers.resolution_decision_key(
        organization_id=ORG,
        decision_kind="merge",
        target_entity_id="t",
        source_entity_ids=["a", "b"],
    )
    d3 = ers.resolution_decision_key(
        organization_id=ORG,
        decision_kind="split",
        target_entity_id="t",
        source_entity_ids=["a", "b"],
    )
    assert d1 == d2 and d1 != d3


def test_input_properties() -> None:
    inp = _input(original_name="A. Lovelace", aliases=["Countess", "  "])
    assert inp.normalized_name == "ada lovelace"
    assert inp.all_names == ["Ada Lovelace", "A. Lovelace", "Countess"]
    assert _input().all_names == ["Ada Lovelace"]


def test_sequence_similarity_handles_empty() -> None:
    assert ers._sequence_similarity("", "x") == 0.0
    assert ers._sequence_similarity("abc", "abc") == 1.0


def test_score_exact_source_id_and_normalized_name() -> None:
    score, matched = ers._score_candidate(
        input_=_input(source_external_id="EXT-1"),
        candidate=_cand(source_external_id="ext 1"),
    )
    assert score == 1.0 and matched == ["exact_source_id", "normalized_name"]

    # Different source ids do not match.
    score, matched = ers._score_candidate(
        input_=_input(source_external_id="A"), candidate=_cand(source_external_id="B")
    )
    assert score == 0.98 and "exact_source_id" not in matched


def test_score_similar_name_and_dissimilar_name() -> None:
    score, matched = ers._score_candidate(
        input_=_input(canonical_name="Ada Lovelaces"), candidate=_cand()
    )
    assert matched == ["similar_name"] and 0.8 < score < 0.9
    score, matched = ers._score_candidate(
        input_=_input(canonical_name="Zed"), candidate=_cand(normalized_name="grace hopper")
    )
    assert matched == [] and score < 0.5


def test_score_alias_branches() -> None:
    score, matched = ers._score_candidate(
        input_=_input(canonical_name="Countess", aliases=["Ada Lovelace"]), candidate=_cand()
    )
    assert "alias_name" in matched and score == 0.96

    score, matched = ers._score_candidate(
        input_=_input(canonical_name="Countess", aliases=["The Countess"]),
        candidate=_cand(aliases=["the countess"]),
    )
    assert "alias_match" in matched and score == 0.95


def test_score_embedding_similarity_and_split_block() -> None:
    low, matched_low = ers._score_candidate(
        input_=_input(canonical_name="Zed", embedding_similarity=-5.0),
        candidate=_cand(normalized_name="grace hopper"),
    )
    high, matched_high = ers._score_candidate(
        input_=_input(canonical_name="Zed", embedding_similarity=7.0),
        candidate=_cand(normalized_name="grace hopper"),
    )
    assert "embedding_similarity" not in matched_low
    assert "embedding_similarity" in matched_high and high > low

    score, matched = ers._score_candidate(
        input_=_input(source_connector="drive"), candidate=_cand(resolution_status="manual_split")
    )
    assert score == 0.0 and matched[-1] == "split_blocked"


def test_thresholds_and_id_builders() -> None:
    svc = EntityResolutionService(auto_merge_threshold=0.9, review_threshold=0.5)
    assert (svc.auto_merge_threshold, svc.review_threshold) == (0.9, 0.5)
    default = EntityResolutionService()
    assert default.auto_merge_threshold >= default.review_threshold

    inp = _input(source_external_id="x")
    entity_id = svc.build_entity_id(inp)
    assert entity_id == ers.entity_resolution_key(
        organization_id=ORG,
        entity_type="Person",
        canonical_name="Ada Lovelace",
        source_external_id="x",
    )
    alias_id = svc.build_alias_id(
        input_=inp, entity_id=entity_id, alias_name="Countess", chunk_id="c"
    )
    assert alias_id != svc.build_alias_id(input_=inp, entity_id=entity_id, alias_name="Countess")
    assert svc.build_candidate_id(input_=inp) == ers.resolution_candidate_key(
        organization_id=ORG,
        entity_type="Person",
        normalized_name="ada lovelace",
        source_external_id="x",
    )
    kwargs = {"organization_id": ORG, "target_entity_id": "t", "source_entity_ids": ["a"]}
    assert svc.build_merge_decision_id(**kwargs) != svc.build_split_decision_id(**kwargs)


def test_score_candidates_sorts_by_score_then_alias_count() -> None:
    svc = EntityResolutionService()
    exact = _cand(canonical_name="Ada Lovelace", alias_count=1)
    other = _cand(canonical_name="Zed", normalized_name="zed", alias_count=9)
    ranked = svc.score_candidates(input_=_input(), candidates=[other, exact])
    assert [c.canonical_name for c in ranked] == ["Ada Lovelace", "Zed"]
    assert ranked[0].score == 0.98 and ranked[0].matched_on == ["normalized_name"]


class _Repo:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.find_kwargs: dict[str, Any] = {}
        self.merge: dict[str, Any] = {}
        self.split: dict[str, Any] = {}

    async def find_entity_resolution_candidates(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.find_kwargs = kwargs
        return self.rows

    async def record_entity_merge_decision(self, **kwargs: Any) -> None:
        self.merge = kwargs

    async def record_entity_split_decision(self, **kwargs: Any) -> None:
        self.split = kwargs


def _row(name: str, **kw: Any) -> dict[str, Any]:
    return {
        "entity_id": str(uuid.uuid4()),
        "canonical_name": name,
        "normalized_name": ers.normalize_entity_name(name),
        "entity_type": "Person",
        **kw,
    }


async def test_resolve_requires_repository_capability() -> None:
    with pytest.raises(TypeError, match="find_entity_resolution_candidates"):
        await EntityResolutionService().resolve_entity(repository=object(), input_=_input())


async def test_resolve_new_when_no_candidates() -> None:
    svc = EntityResolutionService(auto_merge_threshold=0.9, review_threshold=0.6)
    repo = _Repo([])
    result = await svc.resolve_entity(repository=repo, input_=_input(aliases=["Countess"]))
    assert result.status == "new" and result.candidate_score == 0.0
    assert result.canonical_entity_id == svc.build_entity_id(_input())
    assert repo.find_kwargs["aliases"] == ["countess"] and repo.find_kwargs["limit"] == 10


async def test_resolve_auto_merge_review_and_new_by_score() -> None:
    svc = EntityResolutionService(auto_merge_threshold=0.95, review_threshold=0.8)
    exact = _row("Ada Lovelace", alias_count=2, aliases=["Countess"], score=0.1)
    merged = await svc.resolve_entity(repository=_Repo([exact]), input_=_input())
    assert merged.status == "auto_merged" and merged.review_required is False
    assert str(merged.canonical_entity_id) == exact["entity_id"]
    assert merged.reviewed_candidate_id == merged.canonical_entity_id

    near = _row("Ada Lovelaces")
    review = await svc.resolve_entity(repository=_Repo([near]), input_=_input())
    assert review.status == "review" and review.review_required is True
    assert review.canonical_entity_id == svc.build_entity_id(_input())
    assert str(review.reviewed_candidate_id) == near["entity_id"]

    far = _row("Grace Hopper")
    new = await svc.resolve_entity(repository=_Repo([far]), input_=_input())
    assert new.status == "new" and new.review_required is False
    assert str(new.reviewed_candidate_id) == far["entity_id"]


async def test_record_merge_and_split_decisions() -> None:
    svc = EntityResolutionService()
    target, a, b = (str(uuid.uuid4()) for _ in range(3))
    repo = _Repo([])
    merged = await svc.record_merge_decision(
        repository=repo,
        organization_id=ORG,
        target_entity_id=target,
        source_entity_ids=[a, b],
        reason="same person",
        reviewer_id="r1",
    )
    assert merged.decision_id == repo.merge["decision_id"]
    assert merged.source_entity_ids == [uuid.UUID(a), uuid.UUID(b)]
    assert repo.merge["reason"] == "same person" and repo.merge["reviewer_id"] == "r1"

    split = await svc.record_split_decision(
        repository=repo, organization_id=ORG, target_entity_id=target, source_entity_ids=[a]
    )
    assert split.decision_id == repo.split["decision_id"] != merged.decision_id
    assert split.reason is None and repo.split["source_entity_ids"] == [a]


async def test_record_decisions_require_repository_capability() -> None:
    svc = EntityResolutionService()
    kwargs = {
        "organization_id": ORG,
        "target_entity_id": str(uuid.uuid4()),
        "source_entity_ids": [str(uuid.uuid4())],
    }
    with pytest.raises(TypeError, match="record_entity_merge_decision"):
        await svc.record_merge_decision(repository=object(), **kwargs)
    with pytest.raises(TypeError, match="record_entity_split_decision"):
        await svc.record_split_decision(repository=object(), **kwargs)
