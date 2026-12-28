"""Which sentence rests on which source: markers, the verifier, and the words."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from app.domains.chat.services.answer_output import ParsedCitation
from app.domains.chat.services.answer_sources import AnswerSources
from app.domains.chat.services.sentence_sources import (
    SentenceLink,
    SourceRange,
    numbered,
    place_links,
    read_ranges,
    stored_ranges,
)
from app.domains.chat.services.sentence_support import SourceText, SupportIndex, numbers_of
from app.domains.chat.services.source_markers import MarkerSpec, take_out_markers

LEAVE = "Full-time employees receive 28 days of paid leave. Unused days expire on 31 March."
SICK = "Employees report sickness to their manager before 9:30. A note is required on day four."
LAB = "Visitors wear a badge in the laboratory."
BLOCKS = [SourceText("leave", LEAVE), SourceText("sick", SICK), SourceText("lab", LAB)]
SPEC = MarkerSpec("c", 3)


@dataclass
class Claim:
    claim_text: str
    support_status: str = "supported"
    citation_indices: list[int] = field(default_factory=list)


def _resolve(
    raw: str,
    *,
    listed: list[str] | None = None,
    claims: list[Claim] | None = None,
    final: str | None = None,
    blocks: list[SourceText] = BLOCKS,
) -> tuple[dict[str, tuple[str, ...]], list[str | None]]:
    """The backed sentences of the final answer, and the citation list."""
    answer, marks = take_out_markers(raw, SPEC)
    sources = AnswerSources(blocks)
    citations = [
        ParsedCitation(chunk_id=chunk) for chunk in (["leave"] if listed is None else listed)
    ]
    completed = [item.chunk_id for item in sources.read_marks(answer, marks, citations)]
    shown = answer if final is None else final
    cited = [chunk for chunk in completed if chunk in {block.chunk_id for block in blocks}]
    links = sources.link(shown, claims=claims or [], cited=cited)  # type: ignore[arg-type]
    utf16 = shown.encode("utf-16-le")
    return {
        utf16[item.start * 2 : item.end * 2].decode("utf-16-le"): item.chunk_ids
        for item in place_links(shown, links)
    }, completed


def test_a_marker_links_its_sentence_and_completes_the_list() -> None:
    ranges, cited = _resolve("🚀 You get four weeks off.[[c1]] Call your boss early![[c2]] Bye.")
    assert ranges == {
        "🚀 You get four weeks off.": ("leave",),
        "Call your boss early!": ("sick",),
    }
    assert cited == ["leave", "sick"]


def test_several_sources_and_repeated_markers() -> None:
    ranges, _ = _resolve("Rules apply to all of us.[[c1]][[c2]][[c1]]")
    assert ranges == {"Rules apply to all of us.": ("leave", "sick")}


@pytest.mark.parametrize(
    "raw",
    [
        "Rules apply.[[c9]]",  # not a provided block
        "[[c1]] Rules apply.",  # in front of a sentence
        "# Rules apply\n[[c1]]",  # a heading
        "Rules apply.\n```\nopen code [[c1]]",  # code that never ends
        "[[c1]]\nRules apply.",  # before everything
    ],
)
def test_markers_that_link_nothing(raw: str) -> None:
    assert _resolve(raw)[0] == {}


def test_a_marker_alone_on_its_line_belongs_to_the_text_above() -> None:
    assert _resolve("Rules apply.\n[[c1]]\n\nMore.")[0] == {"Rules apply.": ("leave",)}


@pytest.mark.guardrails
def test_a_marker_for_the_wrong_block_is_dropped() -> None:
    sentence = "Report sickness to the manager before 9:30."
    ranges, cited = _resolve(f"{sentence}[[c3]]", listed=["leave", "sick"])
    # The words name the right one.
    assert ranges == {sentence: ("sick",)}
    assert cited == ["leave", "sick"]
    wrong = "Full-time employees receive paid leave."
    assert _resolve(f"{wrong}[[c3]]")[0] == {wrong: ("leave",)}


def test_plain_numbers() -> None:
    # The list and the blocks agree.
    assert _resolve("Rules apply [1].")[0] == {"Rules apply.": ("leave",)}
    sick = "Employees report sickness to their manager before 9:30."
    # Block 2 is not entry 2 of the list: only the words decide.
    listed = ["leave", "lab"]
    assert _resolve(f"{sick} [2]", listed=listed)[0] == {sick: ("sick",)}
    assert _resolve("Rules apply [2].", listed=listed)[0] == {}
    # The model listed a chunk that was never provided.
    assert _resolve("Rules apply [2].", listed=["leave", "forged"])[0] == {}


def test_without_markers_only_clear_sentences_are_linked() -> None:
    raw = (
        "Full-time employees receive 28 days of paid leave. "
        "Full-time employees receive 30 days of paid leave. "
        "Full-time employees do not receive 28 days of paid leave. "
        "You may rest for four weeks. Yes, 28."
    )
    assert _resolve(raw)[0] == {"Full-time employees receive 28 days of paid leave.": ("leave",)}


def test_words_link_only_cited_chunks_and_equal_ones_together() -> None:
    sentence = "Visitors wear a badge in the laboratory."
    assert _resolve(sentence, listed=["leave"])[0] == {}
    twin = [*BLOCKS, SourceText("copy", LAB)]
    assert _resolve(sentence, listed=["copy", "lab"], blocks=twin)[0] == {sentence: ("copy", "lab")}


def test_the_verifier_has_the_last_word() -> None:
    raw = "First rule applies here.[[c1]] Second rule applies there.[[c1]] Third rule is new."
    claims = [
        Claim("first rule applies here", "unsupported"),
        Claim("Second rule applies there", "partially_supported", [2, 9]),
        Claim("The third rule", "supported", [1]),
        Claim("**", "supported", [1]),
    ]
    assert _resolve(raw, listed=["leave", "sick"], claims=claims)[0] == {
        "Second rule applies there.": ("sick",)
    }


def test_a_verdict_without_numbers_keeps_the_marker() -> None:
    raw = "First rule applies here.[[c1]]"
    claims = [Claim("First rule applies here.")]
    assert _resolve(raw, claims=claims)[0] == {"First rule applies here.": ("leave",)}


def test_one_claim_about_two_sentences() -> None:
    claims = [Claim("First rule applies here. Second rule applies there.", "supported", [1])]
    ranges, _ = _resolve("First rule applies here. Second rule applies there.", claims=claims)
    assert list(ranges.values()) == [("leave",), ("leave",)]


def test_a_rewritten_answer_keeps_the_sentences_that_stayed() -> None:
    raw = "Rule one applies.[[c1]] Rule two applies.[[c2]] Rule three applies.[[c1]]"
    final = "Rule one applies. A new thought. Rule three applies.\n\nNote: check it."
    assert _resolve(raw, final=final)[0] == {
        "Rule one applies.": ("leave",),
        "Rule three applies.": ("leave",),
    }


def test_repeated_sentences() -> None:
    raw = "- Yes, it is.[[c1]]\n- Yes, it is.[[c2]]\n- Ok then.[[c1]]\n- Ok then.[[c1]]"
    answer, _ = take_out_markers(raw, SPEC)
    sources = AnswerSources(BLOCKS)
    marks = take_out_markers(raw, SPEC)[1]
    sources.read_marks(answer, marks, [])
    links = sources.link(answer, claims=[], cited=["leave", "sick"])
    assert [link.chunk_ids for link in links] == [("leave",), ("sick",), ("leave",), ("leave",)]
    # One is gone: it is not known which, unless all have the same source.
    shorter = "- Yes, it is.\n- Ok then."
    assert [item.chunk_ids for item in place_links(shorter, links)] == [("leave",)]


def test_storage_round_trip() -> None:
    answer = "🚀 One. Two."
    ranges = place_links(answer, [SentenceLink("🚀 One", ("a", "b")), SentenceLink("Two")])
    assert ranges == (SourceRange(0, 7, ("a", "b")),)
    stored = {"sentence_sources": stored_ranges(answer, ranges)}
    assert read_ranges(answer, stored) == ranges
    # Another text, an old message, and damaged data: not known.
    assert read_ranges("Some other text", stored) is None
    assert read_ranges(answer, None) is None
    assert read_ranges(answer, {"sentence_sources": []}) is None
    broken: dict[str, Any] = {"length": stored["sentence_sources"]["length"], "ranges": [{}]}
    assert read_ranges(answer, {"sentence_sources": broken}) is None


def test_numbers_count_the_citations_the_reader_gets() -> None:
    ranges = (SourceRange(0, 4, ("a", "b")), SourceRange(5, 9, ("b",)))
    assert numbered(None, ["a"]) is None

    def shown(cited: list[str | None]) -> list[tuple[int, list[int]]]:
        return [(item.start, item.citation_numbers) for item in numbered(ranges, cited) or []]

    assert shown(["b", "a"]) == [(0, [1, 2]), (5, [1])]
    # Restricted or deleted since: no number, and the rest still counts the shown list.
    assert shown([None, "a"]) == [(0, [2])]
    assert shown([]) == []


def test_numbers_of_any_script() -> None:
    assert numbers_of("1,000 and 1.000 and ۱۰۰۰") == {"1000"}
    assert numbers_of("3.5 % und 3,5 % und ٣٫٥") == {"3.5"}


def test_a_marker_in_another_language_counts() -> None:
    index = SupportIndex(BLOCKS)
    assert index.contradicts("Mitarbeitende erhalten bezahlten Urlaub.", "leave") is False
    assert index.contradicts("Employees report sickness before 9:30.", "sick") is False
    assert index.contradicts("Visitors wear a badge in the laboratory.", "leave") is True
