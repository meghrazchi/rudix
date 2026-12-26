"""Aggregation, intervals, counts, breakdowns and the report (R18-05)."""

from __future__ import annotations

import pytest

from app.domains.evaluations.metrics.aggregate import (
    QuestionUnit,
    counts_of,
    scope_blocks,
    unit_value,
)
from app.domains.evaluations.metrics.bootstrap import StatsConfig
from app.domains.evaluations.metrics.ops_report import operations_report
from app.domains.evaluations.metrics.report import (
    MAX_GROUPS_PER_DIMENSION,
    build_report,
    strip_report,
)

CFG = StatsConfig(resamples=200, level=0.9, seed=3)


def record(mrr=None, faith=None, expected=False, refused=False, ops=None):
    return {
        "retrieval": {"mrr": mrr},
        "answer": {"faithfulness": faith},
        "refusal": {"expected_refuse": expected, "refused": refused},
        "operations": ops or {},
    }


def mean_block(units, family, name, *, config, scope):
    return scope_blocks(units, config=config, scope=scope)[0][family][name]


def refusal_block(units, *, config, scope):
    return scope_blocks(units, config=config, scope=scope)[1]


def quality_blocks(units, *, config, scope):
    return scope_blocks(units, config=config, scope=scope)[0]


def unit(qid, *records, weight=1.0, errored=0, skipped=0, missing=0, **dims):
    return QuestionUnit(
        question_id=qid,
        weight=weight,
        dimensions={k: v for k, v in dims.items()},
        records=list(records),
        errored=errored,
        skipped=skipped,
        reference_missing=missing,
    )


def test_unit_value_averages_trials_and_ignores_null_and_bool():
    u = unit("a", record(mrr=1.0), record(mrr=0.5), record(mrr=None))
    assert unit_value(u, "retrieval", "mrr") == 0.75
    assert unit_value(u, "answer", "faithfulness") is None
    odd = unit("b", {"retrieval": {"mrr": True}}, {"retrieval": None})
    assert unit_value(odd, "retrieval", "mrr") is None


def test_weighted_mean_counts_and_interval():
    units = [
        unit("a", record(mrr=1.0), weight=3.0, errored=1),
        unit("b", record(mrr=0.0), weight=1.0, skipped=2, missing=1),
        unit("c", record(mrr=0.5), weight=1.0),
    ]
    block = mean_block(units, "retrieval", "mrr", config=CFG, scope="run")
    assert block["value"] == pytest.approx((3.0 + 0.0 + 0.5) / 5)
    assert block["n"] == 3 and block["method"] == "heuristic"
    assert (block["errored"], block["skipped"]) == (1, 3)
    assert block["ci"] is not None and block["ci"]["level"] == 0.9
    assert "ci_skipped" not in block
    again = mean_block(units, "retrieval", "mrr", config=CFG, scope="run")
    assert again == block
    assert counts_of(units).as_dict() == {
        "scored": 3,
        "errored": 1,
        "skipped": 2,
        "reference_missing": 1,
    }


def test_metric_without_values_is_null_not_zero_and_errored_are_shown():
    units = [unit("a", errored=2), unit("b", record(mrr=None))]
    block = mean_block(units, "retrieval", "mrr", config=CFG, scope="run")
    assert block["value"] is None and block["n"] == 0 and block["ci"] is None
    assert block["ci_skipped"] == "no_value"
    assert block["errored"] == 2
    every = quality_blocks([], config=CFG, scope="run")
    assert every["answer"]["faithfulness"]["value"] is None
    single = mean_block([unit("a", record(mrr=0.4))], "retrieval", "mrr", config=CFG, scope="x")
    assert single["value"] == 0.4 and single["ci"] is None  # one question has no interval
    assert single["ci_skipped"] == "too_few_units"


def test_all_items_errored_report():
    report = build_report([unit("a", errored=2), unit("b", errored=1)], k=5, config=CFG)
    assert report["counts"]["scored"] == 0 and report["counts"]["errored"] == 3
    assert report["metrics"]["retrieval"]["mrr"]["value"] is None
    assert report["refusal"]["precision"]["value"] is None
    assert report["operations"]["latency_ms"] == {}
    assert report["operations"]["per_item"]["cost_usd"]["value"] is None


def test_refusal_precision_recall_hand_computed():
    # expected refuse: q1 refused, q2 answered; expected answer: q3 refused, q4 answered.
    units = [
        unit("q1", record(expected=True, refused=True)),
        unit("q2", record(expected=True, refused=False)),
        unit("q3", record(expected=False, refused=True)),
        unit("q4", record(expected=False, refused=False)),
    ]
    block = refusal_block(units, config=CFG, scope="run")
    assert block["precision"]["value"] == 0.5  # 1 of 2 refusals was expected
    # the denominators: precision over refusals, recall over expected refusals
    assert (block["precision"]["n"], block["recall"]["n"], block["accuracy"]["n"]) == (2, 2, 4)
    assert block["recall"]["value"] == 0.5  # 1 of 2 expected refusals happened
    assert block["accuracy"]["value"] == 0.5
    assert (block["expected_refusals"], block["refusals"]) == (2, 2)
    assert block["precision"]["ci"] is not None


def test_refusal_undefined_and_trial_fractions():
    none_expected = refusal_block(
        [unit("a", record(expected=False, refused=False))], config=CFG, scope="s"
    )
    assert none_expected["precision"]["value"] is None and none_expected["precision"]["n"] == 0
    assert none_expected["precision"]["ci_skipped"] == "no_value"
    assert none_expected["recall"]["value"] is None
    assert none_expected["accuracy"]["value"] == 1.0
    # two trials, refused once: half a refusal
    half = refusal_block(
        [unit("a", record(expected=True, refused=True), record(expected=True, refused=False))],
        config=CFG,
        scope="s",
    )
    assert half["recall"]["value"] == 0.5
    skipped_shape = refusal_block([unit("a", {"refusal": "bad"})], config=CFG, scope="s")
    assert skipped_shape["accuracy"]["value"] is None


def test_operations_percentiles_and_means():
    def ops(total, llm, cost, calls=None):
        return {
            "latency_ms": {"total": total, "llm": llm},
            "input_tokens": 10.0,
            "output_tokens": 5.0,
            "model_calls": calls,
            "cost_usd": cost,
        }

    units = [
        unit("a", record(ops=ops(100, 50, 0.01, 2.0)), record(ops=ops(300, 70, 0.03)), errored=1),
        unit("b", record(ops=ops(200, 60, 0.02))),
        unit("c", {"operations": "bad"}),
    ]
    out = operations_report(units, config=CFG, scope="run")
    total = out["latency_ms"]["total"]
    assert (total["p50"], total["p95"], total["n"], total["errored"]) == (200.0, 300.0, 3, 1)
    assert out["latency_ms"]["llm"]["method"] == "measured"
    cost = out["per_item"]["cost_usd"]
    assert cost["value"] == pytest.approx(0.02) and cost["total"] == pytest.approx(0.06)
    assert cost["ci"] is not None and cost["n"] == 3
    assert out["per_item"]["model_calls"]["n"] == 1
    assert out["per_item"]["model_calls"]["ci"] is None
    assert out["per_item"]["model_calls"]["ci_skipped"] == "too_few_units"
    assert cost["unit"] == "item"


def _units():
    return [
        unit(
            "a",
            record(mrr=1.0, expected=False),
            tag=["billing", "faq"],
            language=["en"],
            document_type=["pdf"],
            difficulty=["easy"],
            expected_behavior=["answer"],
        ),
        unit(
            "b",
            record(mrr=0.0, expected=True, refused=True),
            errored=1,
            tag=["billing"],
            language=["de"],
            document_type=["unknown"],
            difficulty=["unspecified"],
            expected_behavior=["refuse"],
        ),
        unit("c", errored=1, skipped=1),
    ]


def test_report_breakdowns_and_run_level_block():
    report = build_report(_units(), k=5, config=CFG, trials=2)
    assert report["version"] == 1 and report["method"] == "heuristic"
    assert report["k"] == 5 and report["trials"] == 2 and report["questions"] == 3
    stats = report["statistics"]
    assert (stats["seed"], stats["resamples"], stats["level"]) == (3, 200, 0.9)
    assert stats["method"] == "bootstrap_percentile" and "weight" in stats["weighting"]
    assert stats["resampling_unit"] == {"quality": "question", "operations": "item"}
    assert stats["group_resamples"] == 200 and stats["max_work"] == 10_000_000
    assert report["metrics"]["answer"]["relevance"]["method"] == "unavailable"
    assert report["counts"] == {"scored": 2, "errored": 2, "skipped": 1, "reference_missing": 0}
    assert report["metrics"]["retrieval"]["mrr"]["value"] == 0.5
    tags = report["breakdowns"]["tag"]
    assert set(tags) == {"billing", "faq"}
    assert tags["billing"]["questions"] == 2
    assert tags["billing"]["metrics"]["retrieval"]["mrr"]["value"] == 0.5
    assert tags["faq"]["metrics"]["retrieval"]["mrr"]["value"] == 1.0
    assert tags["billing"]["counts"]["errored"] == 1
    assert set(report["breakdowns"]["language"]) == {"en", "de"}
    assert set(report["breakdowns"]["expected_behavior"]) == {"answer", "refuse"}
    assert report["breakdowns"]["difficulty"]["easy"]["refusal"]["accuracy"]["value"] == 1.0
    assert build_report(_units(), k=5, config=CFG, trials=2) == report


def test_breakdown_groups_are_capped_and_ranked():
    many = [
        unit(f"q{i}", record(mrr=1.0), tag=[f"t{i:03d}"] + (["common"] if i else []))
        for i in range(MAX_GROUPS_PER_DIMENSION + 5)
    ]
    groups = build_report(many, k=5, config=CFG)["breakdowns"]["tag"]
    assert len(groups) == MAX_GROUPS_PER_DIMENSION
    assert "common" in groups


def test_groups_use_fewer_resamples_and_the_work_cap_skips_intervals():
    cfg = StatsConfig(resamples=120, group_resamples=60, level=0.9, seed=3)
    units = [unit(f"q{i}", record(mrr=i / 10), tag=["a"]) for i in range(6)]
    report = build_report(units, k=5, config=cfg)
    assert report["metrics"]["retrieval"]["mrr"]["ci"]["resamples"] == 120
    group = report["breakdowns"]["tag"]["a"]["metrics"]["retrieval"]["mrr"]
    assert group["ci"]["resamples"] == 60
    capped = build_report(units, k=5, config=StatsConfig(resamples=120, max_work=100))
    block = capped["metrics"]["retrieval"]["mrr"]
    assert block["value"] is not None and block["ci"] is None
    assert block["ci_skipped"] == "work_cap"


def test_strip_report_removes_it_from_the_summary_and_the_targets():
    summary = {
        "retrieval_hit_rate": 0.5,
        "metric_report": {"big": 1},
        "comparison_targets": [{"label": "a", "metric_report": {"big": 1}}, "odd"],
    }
    slim = strip_report(summary)
    assert slim == {"retrieval_hit_rate": 0.5, "comparison_targets": [{"label": "a"}, "odd"]}
    assert "metric_report" in summary
    assert strip_report({"x": 1}) == {"x": 1}
