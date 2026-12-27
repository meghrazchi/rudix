"""The offline benchmark of file relations runs, and its floor holds on two languages."""

from __future__ import annotations

import re

import pytest

from scripts import graph_relations_benchmark
from scripts.graph_relations.corpus import build_corpus
from scripts.graph_relations.evaluate import Edge, KindScore, relation_scores, wrong_edges


def test_scores_count_wrong_and_missing_relations() -> None:
    corpus = build_corpus(languages=["en"])
    start, end = next(iter(corpus.truth["reference"]))
    edges = [Edge("REFERENCES", start, end), Edge("REFERENCES", end, start)]
    scores = relation_scores(corpus, edges)
    assert scores["REFERENCES"].precision == 0.5
    assert 0 < scores["reference"].recall < 1
    assert len(wrong_edges(corpus, edges)) == 1
    assert (KindScore(0, 0, 0, 0).recall, KindScore(0, 0, 0, 0).precision) == (1.0, 1.0)


def _all_documents(section: str) -> float:
    match = re.search(r"^  all .*all documents (\S+)", section, re.MULTILINE)
    assert match is not None
    return float(match.group(1))


def _tokens(section: str) -> float:
    match = re.search(r"tokens (\d+)", section)
    assert match is not None
    return float(match.group(1))


@pytest.mark.timeout(300)  # many documents and questions; a busy machine needs longer
def test_relations_are_right_and_help_without_more_tokens(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # The settings of the test run stay as they are for the tests after this one.
    monkeypatch.setattr(graph_relations_benchmark, "prepare_environment", lambda: None)
    assert graph_relations_benchmark.main(["--languages", "en", "de", "--errors"]) == 0
    printed = capsys.readouterr().out
    assert "relations between organizations: 0, unreadable shown: 0" in printed
    for found, total in re.findall(r"(?:recall|precision) (\d+)/(\d+)", printed):
        assert int(found) >= 0.95 * int(total)
    without, _, related = printed.partition("without:")[2].partition("with relations:")
    assert _tokens(related) < _tokens(without)
    assert _all_documents(related) > _all_documents(without)
