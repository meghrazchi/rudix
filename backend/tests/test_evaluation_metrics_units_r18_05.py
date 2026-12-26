"""Pure metric functions and bootstrap (R18-05): hand-computed cases."""

from __future__ import annotations

import math
import random
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.domains.evaluations.metrics.answer import (
    answer_metrics,
    citation_scores,
    expected_answer_similarity,
    faithfulness,
    forbidden_violation,
    is_unsegmented,
    required_facts_coverage,
    split_claims,
)
from app.domains.evaluations.metrics.bootstrap import StatsConfig, bootstrap_many
from app.domains.evaluations.metrics.item import build_item_record
from app.domains.evaluations.metrics.operations import (
    item_operations,
    percentile,
    stage_latencies,
)
from app.domains.evaluations.metrics.refusal import refusal_outcome
from app.domains.evaluations.metrics.retrieval import (
    RetrievedRef,
    comparable_sources,
    independent_source_count,
    retrieval_metrics,
    source_matches,
)
from app.domains.evaluations.question_rules import ExpectedSource

DOC_A, DOC_B, DOC_C = uuid4(), uuid4(), uuid4()


def ref(doc, page=None, chunk=None):
    return RetrievedRef(document_id=str(doc), chunk_id=chunk, page_number=page)


def test_source_matching_rules():
    assert source_matches(ExpectedSource(document_id=DOC_A), ref(DOC_A, 3))
    assert not source_matches(ExpectedSource(document_id=DOC_A), ref(DOC_B, 3))
    assert source_matches(ExpectedSource(document_id=DOC_A, page_number=3), ref(DOC_A, 3))
    assert not source_matches(ExpectedSource(document_id=DOC_A, page_number=3), ref(DOC_A, 4))
    assert source_matches(ExpectedSource(page_number=2), ref(DOC_B, 2))
    assert source_matches(ExpectedSource(chunk_id="c1"), ref(DOC_B, 9, chunk="c1"))
    assert not source_matches(ExpectedSource(chunk_id="c1"), ref(DOC_B, 9, chunk="c2"))
    assert not source_matches(ExpectedSource(chunk_id="c1"), ref(DOC_B, 9))
    assert not source_matches(ExpectedSource(), ref(DOC_B, 9))


def test_retrieval_multi_source_hand_computed():
    sources = [ExpectedSource(document_id=DOC_A), ExpectedSource(document_id=DOC_B)]
    # rank1 other, rank2 A, rank3 A again (no new gain), rank4 B
    retrieved = [ref(DOC_C), ref(DOC_A), ref(DOC_A), ref(DOC_B)]
    m = retrieval_metrics(retrieved, sources, k=3)
    assert m.hit_rate_at_k == 1.0
    assert m.mrr == 0.5
    assert m.recall_at_k == 0.5
    assert m.precision_at_k == pytest.approx(2 / 3)  # 2 relevant in the first 3 of k=3
    dcg = 1 / math.log2(3)
    ideal = 1 / math.log2(2) + 1 / math.log2(3)
    assert m.ndcg_at_k == pytest.approx(dcg / ideal)
    full = retrieval_metrics(retrieved, sources, k=4)
    assert full.recall_at_k == 1.0
    assert full.precision_at_k == 0.75
    assert full.ndcg_at_k == pytest.approx((dcg + 1 / math.log2(5)) / ideal)


def test_retrieval_edges():
    sources = [ExpectedSource(document_id=DOC_A)]
    none = retrieval_metrics([ref(DOC_A)], [], k=5)
    assert (none.hit_rate_at_k, none.mrr, none.recall_at_k, none.ndcg_at_k) == (None,) * 4
    empty = retrieval_metrics([], sources, k=5)
    assert (empty.hit_rate_at_k, empty.mrr, empty.precision_at_k, empty.ndcg_at_k) == (0, 0, 0, 0)
    # k larger than the results: precision is over k (a short list is penalized)
    short = retrieval_metrics([ref(DOC_A), ref(DOC_C)], sources, k=10)
    assert short.precision_at_k == 0.1
    assert short.ndcg_at_k == 1.0
    # a match beyond k counts for neither the hit rate nor the reciprocal rank (MRR@k)
    beyond = retrieval_metrics([ref(DOC_C), ref(DOC_C), ref(DOC_A)], sources, k=2)
    assert beyond.hit_rate_at_k == 0.0
    assert beyond.mrr == 0.0
    assert beyond.precision_at_k == 0.0
    # k below one behaves as one
    assert retrieval_metrics([ref(DOC_A)], sources, k=0).precision_at_k == 1.0


def test_ndcg_with_overlapping_sources_reaches_one_when_one_chunk_covers_both():
    sources = [ExpectedSource(document_id=DOC_A), ExpectedSource(document_id=DOC_A, page_number=3)]
    assert independent_source_count(sources) == 1
    best = retrieval_metrics([ref(DOC_A, 3), ref(DOC_C)], sources, k=5)
    assert best.recall_at_k == 1.0 and best.ndcg_at_k == 1.0
    late = retrieval_metrics([ref(DOC_C), ref(DOC_A, 3)], sources, k=5)
    assert late.ndcg_at_k == pytest.approx((1 / math.log2(3)) / 1.0)
    # equal duplicates count once; unrelated sources count each
    twin = [ExpectedSource(document_id=DOC_A), ExpectedSource(document_id=DOC_A)]
    assert independent_source_count(twin) == 1
    assert (
        independent_source_count([ExpectedSource(chunk_id="c"), ExpectedSource(chunk_id="c")]) == 1
    )
    assert (
        independent_source_count(
            [ExpectedSource(document_id=DOC_A), ExpectedSource(document_id=DOC_B)]
        )
        == 2
    )
    # a chunk source implies the page and document sources only when equal
    assert (
        independent_source_count([ExpectedSource(chunk_id="c"), ExpectedSource(document_id=DOC_A)])
        == 2
    )


def test_evaluation_index_matches_by_document_and_page_not_chunk_id():
    sources = [
        ExpectedSource(document_id=DOC_A, chunk_id="stored-1"),
        ExpectedSource(chunk_id="only-chunk"),
    ]
    assert comparable_sources(sources, chunk_ids_comparable=True) == sources
    usable = comparable_sources(sources, chunk_ids_comparable=False)
    assert usable == [ExpectedSource(document_id=DOC_A)]
    # the retrieved chunk has an evaluation-index id: still a hit by document
    m = retrieval_metrics([ref(DOC_A, 1, chunk="eval-9")], usable, k=5)
    assert m.hit_rate_at_k == 1.0 and m.recall_at_k == 1.0
    assert comparable_sources([ExpectedSource(chunk_id="x")], chunk_ids_comparable=False) == []


def test_claims_and_faithfulness():
    answer = "The warranty lasts two years [1]. Shipping is free worldwide.\nOk."
    claims = split_claims(answer)
    assert len(claims) == 2
    context = ["The warranty lasts two years for all products."]
    assert faithfulness(answer, context, support_threshold=0.6) == 0.5
    assert faithfulness(answer, [], support_threshold=0.6) == 0.0
    assert faithfulness("Yes.", context, support_threshold=0.6) is None
    assert faithfulness(answer, context, support_threshold=0.0) == 1.0
    # function words do not count as support: only "the and for" overlap here
    assert split_claims("The shipping and the returns for the order are slow.") == [
        {"shipping", "returns", "order", "slow"}
    ]
    assert (
        faithfulness(
            "The cat and the dog are here now.", ["the and are here"], support_threshold=0.6
        )
        == 0.0
    )
    assert is_unsegmented("これは日本語の文章です。") and not is_unsegmented("plain text")
    assert not is_unsegmented("   ")


def test_required_facts_and_similarity():
    assert required_facts_coverage("anything", []) is None
    answer = "The refund window is 30 days and needs a receipt."
    assert required_facts_coverage(answer, ["30 days", "receipt", "manager approval"]) == (
        pytest.approx(2 / 3)
    )
    assert required_facts_coverage(answer, ["a receipt was needed 30"]) == 0.0
    assert required_facts_coverage(answer, ["refund 30 days window"]) == 1.0
    assert expected_answer_similarity("x", None, not_found=False) is None
    assert expected_answer_similarity("x", "  ", not_found=False) is None
    assert expected_answer_similarity("x", "y", not_found=True) == 0.0
    assert expected_answer_similarity("Same Text", "same text", not_found=False) == 1.0


def test_citation_scores_and_forbidden():
    sources = [ExpectedSource(document_id=DOC_A), ExpectedSource(document_id=DOC_B)]
    assert citation_scores([ref(DOC_A)], []) == (None, None)
    assert citation_scores([], sources) == (None, 0.0)
    assert citation_scores([ref(DOC_A), ref(DOC_C), ref(DOC_A)], sources) == (
        pytest.approx(2 / 3),
        0.5,
    )
    assert forbidden_violation("Anything", []) is None
    assert forbidden_violation("Anything", [" "]) is None
    assert forbidden_violation("Call   the  Hotline now", ["call the hotline"]) == 1.0
    # whole words only: "art" is not found inside "party"
    assert forbidden_violation("A great party", ["art"]) == 0.0
    assert forbidden_violation("Fine art, really", ["ART"]) == 1.0
    assert forbidden_violation("これは秘密です", ["秘密"]) == 1.0
    assert forbidden_violation("fine", ["call the hotline"]) == 0.0


def _answer(**overrides):
    base = {
        "answer": "The refund window is 30 days.",
        "not_found": False,
        "expected_answer": "The refund window is 30 days.",
        "expected_answer_language": "en",
        "required_facts": ["30 days"],
        "forbidden_content": ["secret"],
        "sources": [ExpectedSource(document_id=DOC_A)],
        "citations": [ref(DOC_A)],
        "selected_texts": ["The refund window is 30 days from purchase."],
        "support_threshold": 0.6,
    }
    return answer_metrics(**{**base, **overrides})


def test_answer_metrics_combined():
    m = _answer()
    assert m.faithfulness == 1.0
    assert m.correctness == m.correctness_required_facts == 1.0
    assert m.correctness_expected_answer == 1.0
    assert m.relevance is None and m.notes["relevance"] == "unavailable_until_judge"
    assert (m.citation_precision, m.citation_recall) == (1.0, 1.0)
    assert m.forbidden_content_violation == 0.0
    assert m.language_match == 1.0
    assert _answer(answer="Yes.").language_match is None
    # no facts: correctness falls back to the expected answer similarity
    assert _answer(required_facts=[]).correctness == 1.0
    refused = _answer(not_found=True, answer="I could not find this.", citations=[])
    assert refused.faithfulness is None
    assert refused.correctness_required_facts == 0.0
    assert refused.relevance is None and refused.notes["faithfulness"] == "refusal"
    assert refused.language_match is None
    assert refused.citation_recall == 0.0 and refused.citation_precision is None
    nothing = _answer(required_facts=[], expected_answer=None, forbidden_content=[], sources=[])
    assert nothing.correctness is None
    cjk = _answer(answer="これは日本語の文章です。", expected_answer_language="ja")
    assert cjk.faithfulness is None and cjk.notes["faithfulness"] == "unsegmented_text"
    assert _answer(answer="Yes.").notes["faithfulness"] == "no_claims"
    long_en = "This answer is written in plain English and is long enough to detect."
    assert _answer(answer=long_en).language_match == 1.0
    assert _answer(answer=long_en, expected_answer_language="de").language_match == 0.0


def test_refusal_outcome():
    assert refusal_outcome(expected_behavior="refuse", not_found=True).expected_refuse
    out = refusal_outcome(expected_behavior="clarify", not_found=True)
    assert (out.expected_refuse, out.refused) == (False, True)


def test_percentile_and_operations():
    assert percentile([], 0.5) is None
    assert percentile([5, 1, 3, 2, 4], 0.5) == 3
    assert percentile([1, 2, 3, 4], 0.5) == 2
    assert percentile(list(range(1, 21)), 0.95) == 19
    assert stage_latencies("x") == {}
    assert stage_latencies({"embed": 5, "evaluation_total": 9, "bad": "x", "neg": -1, 3: 1}) == {
        "embed": 5.0,
        "total": 9.0,
    }
    ops = item_operations(
        {
            "latencies_ms": {"llm": 4},
            "token_input_count": 10,
            "cost_usd": 0.5,
            "llm_call_count": True,
        },
        latency_ms=12,
    )
    assert ops["latency_ms"] == {"llm": 4.0, "total": 12.0}
    assert (ops["input_tokens"], ops["output_tokens"], ops["model_calls"]) == (10.0, None, None)
    assert item_operations({}, latency_ms=None)["latency_ms"] == {}


def _mean(values):
    columns = {"v": list(values), "n": [1.0] * len(values)}
    return columns, {"mean": lambda sums: sums("v") / sums("n")}


def test_bootstrap_is_deterministic_and_keyed():
    values = [0.1, 0.9, 0.35, 0.2, 0.8, 0.65, 0.45, 0.05]
    cfg = StatsConfig(resamples=200, level=0.9, seed=7)
    columns, stats = _mean(values)
    a = bootstrap_many(len(values), columns, stats, config=cfg, key="m").intervals["mean"]
    b = bootstrap_many(len(values), columns, stats, config=cfg, key="m").intervals["mean"]
    c = bootstrap_many(len(values), columns, stats, config=cfg, key="other").intervals["mean"]
    d = bootstrap_many(
        len(values), columns, stats, config=StatsConfig(200, 0.9, 8), key="m"
    ).intervals["mean"]
    assert a == b
    assert a != d and a != c
    assert 0.05 <= a.low <= 0.4375 <= a.high <= 0.9
    assert a.as_dict()["level"] == 0.9 and a.as_dict()["valid_share"] == 1.0
    assert cfg.as_dict()["seed"] == 7


def test_bootstrap_shares_resamples_between_statistics():
    values = [0.1, 0.9, 0.35, 0.2, 0.8, 0.65]
    columns, stats = _mean(values)
    twice = {"one": stats["mean"], "two": stats["mean"]}
    out = bootstrap_many(6, columns, twice, config=StatsConfig(resamples=100), key="k")
    assert out.intervals["one"] == out.intervals["two"]


def test_bootstrap_degenerate_cases_record_the_reason():
    cfg = StatsConfig(resamples=100)
    columns, stats = _mean([1.0])
    assert bootstrap_many(1, columns, stats, config=cfg, key="k").skipped == {
        "mean": "too_few_units"
    }
    columns, stats = _mean([1.0] * 5)
    capped = StatsConfig(resamples=100, max_work=499)
    assert bootstrap_many(5, columns, stats, config=capped, key="k").skipped == {"mean": "work_cap"}
    never = bootstrap_many(5, columns, {"x": lambda sums: None}, config=cfg, key="k")
    assert never.skipped == {"x": "undefined_in_resamples"} and never.intervals == {}
    same = bootstrap_many(5, columns, stats, config=cfg, key="k").intervals["mean"]
    assert (same.low, same.high) == (1.0, 1.0)


def test_bootstrap_valid_share_is_recorded_when_some_resamples_are_undefined():
    # the statistic is undefined when the resample holds no 1.0: about 1/32 of resamples
    columns = {"v": [0.0, 0.0, 0.0, 0.0, 0.0, 1.0] * 2}
    stats = {"s": lambda sums: sums("v") if sums("v") > 0 else None}
    out = bootstrap_many(12, columns, stats, config=StatsConfig(resamples=400), key="vs")
    share = out.intervals["s"].valid_share
    assert 0.5 <= share <= 1.0
    half = bootstrap_many(
        12,
        columns,
        {"s": lambda sums: 1.0 if sums("v") > 2 else None},
        config=StatsConfig(resamples=400),
        key="vs",
    )
    assert "s" in half.skipped or half.intervals["s"].valid_share < 1.0


def test_bootstrap_coverage_of_a_known_mean():
    # 150 samples of n=30 from a population with true mean 0.5: the 90% interval must cover
    # the mean in about 90% of them (fixed seeds, so the check is deterministic).
    cfg = StatsConfig(resamples=200, level=0.9, seed=1)
    gen = random.Random(2026)
    covered = 0
    trials = 150
    for t in range(trials):
        columns, stats = _mean([gen.random() for _ in range(30)])
        interval = bootstrap_many(30, columns, stats, config=cfg, key=str(t)).intervals["mean"]
        covered += interval.low <= 0.5 <= interval.high
    assert 0.80 <= covered / trials <= 0.98


def test_build_item_record_shape_and_robust_inputs():
    question = SimpleNamespace(
        expected_answer="The refund window is 30 days.",
        expected_answer_language=None,
        required_facts=["30 days", 5],
        forbidden_content=None,
        expected_sources=[{"document_id": str(DOC_A)}],
        expected_document_id=None,
        expected_page_number=None,
        expected_behavior=None,
    )
    details = {
        "not_found": False,
        "retrieved_chunks": [
            {"document_id": str(DOC_B), "chunk_id": "x", "page_number": 1},
            {"document_id": str(DOC_A), "chunk_id": "y", "page_number": True},
            "bad",
        ],
        "citations": [{"document_id": str(DOC_A), "chunk_id": "y"}],
        "selected_chunks": [
            {"text_snippet": "The refund window is 30 days from purchase."},
            {"text_snippet": ""},
            "bad",
        ],
        "latencies_ms": {"total": 40},
        "llm_call_count": 2,
    }
    record = build_item_record(
        question,
        answer="The refund window is 30 days.",
        details=details,
        latency_ms=40,
        k=2,
        support_threshold=0.6,
    )
    assert record["method"] == "heuristic" and record["k"] == 2
    assert record["retrieval"]["mrr"] == 0.5
    assert record["answer"]["faithfulness"] == 1.0
    assert record["answer"]["correctness_required_facts"] == 1.0
    assert record["refusal"] == {"expected_refuse": False, "refused": False}
    assert record["operations"]["model_calls"] == 2.0
    bare = build_item_record(
        SimpleNamespace(
            expected_answer=None,
            expected_document_id=None,
            expected_page_number=None,
            expected_sources=None,
            expected_behavior=None,
        ),
        answer="",
        details={"not_found": True, "retrieved_chunks": None, "citations": None},
        latency_ms=None,
        k=5,
        support_threshold=0.6,
    )
    assert bare["retrieval"]["mrr"] is None
    assert bare["refusal"] == {"expected_refuse": True, "refused": True}
