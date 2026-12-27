"""Finding a quote again in another rendering of the same text."""

from __future__ import annotations

import pytest

from app.domains.chat.services.quote_finder import best_passage, sentences
from app.domains.documents.services.source_regions import (
    SourceRegion,
    locate_quote,
    parse_regions,
)
from app.domains.documents.services.text_anchor import (
    find_folded,
    find_passage,
    fold,
    locate_on_pages,
)


@pytest.mark.parametrize(
    ("source", "quote", "found"),
    [
        (
            "Annual  leave\nis twenty days.",
            "annual leave is twenty days",
            "Annual  leave\nis twenty days",
        ),
        ("The reimburse-\nment is paid.", "reimbursement", "reimburse-\nment"),
        ("An o\ufb03cial \ufb01le", "official file", "o\ufb03cial \ufb01le"),
        ("| Rate | 4.5 % |", "Rate 4.5 %", "Rate | 4.5 %"),
        (
            "\u0647\u0632\u06cc\u0646\u0647 \u0645\u06cc\u200c\u0634\u0648\u062f",
            "\u0645\u064a \u0634\u0648\u062f",
            "\u0645\u06cc\u200c\u0634\u0648\u062f",
        ),
    ],
)
def test_a_quote_is_found_through_layout_differences(source: str, quote: str, found: str) -> None:
    span = find_passage(source, quote)
    assert span is not None and source[span[0] : span[1]] == found


def test_absent_or_empty_quotes_are_not_found() -> None:
    assert find_passage("Annual leave", "sick leave") is None
    assert find_passage("Annual leave", " - ") is None
    assert find_folded("abc", "") is None
    assert find_folded("abc", "x") is None


def test_repeated_passage_needs_context() -> None:
    text = "oneSAMEtwoSAMEthree"
    assert find_folded(text, "SAME") is None
    assert find_folded(text, "SAME", before="two") == (10, 14)
    assert find_folded(text, "SAME", after="two") == (3, 7)


PAGES = [(4, "Intro. The rule is\nstrict. Pay"), (5, "ment is due in May. The rule is strict.")]
CHUNK = "Intro. The rule is strict. Payment is due in May. The rule is strict."


def on_pages(quote: str, *, last: bool = False, **kw: int | None) -> list[tuple[int, str]]:
    start = CHUNK.rindex(quote) if last else CHUNK.index(quote)
    spans = locate_on_pages(PAGES, chunk_text=CHUNK, start=start, end=start + len(quote), **kw)
    return [(s.page_number, dict(PAGES)[s.page_number][s.start : s.end]) for s in spans]


def test_quote_is_placed_on_its_page() -> None:
    assert on_pages("The rule is strict.") == [(4, "The rule is\nstrict.")]
    assert on_pages("The rule is strict.", last=True) == [(5, "The rule is strict.")]
    assert on_pages("Payment is due in May.") == [(4, "Pay"), (5, "ment is due in May.")]


def test_page_hint_decides_only_a_tie_with_one_place_on_that_page() -> None:
    pages = [(1, "Same."), (2, "Same."), (3, "Same. Same.")]
    kw = {"chunk_text": "Same.", "start": 0, "end": 5}
    assert [s.page_number for s in locate_on_pages(pages, page_hint=2, **kw)] == [2]
    assert locate_on_pages(pages, page_hint=3, **kw) == []
    assert locate_on_pages(pages, page_hint=9, **kw) == []
    assert locate_on_pages(pages, chunk_text="--", start=0, end=2, page_hint=1) == []


def test_stored_regions_are_read_defensively() -> None:
    good = {
        "page": 2,
        "start": 5,
        "end": 9,
        "boxes": [[0.1, 0.2, 0.5, 0.3], [1, 1], [0.5, 0, 0.1, 1]],
    }
    bad = [None, {"page": 1}, {"page": 0, "start": 0, "end": 3}, {"page": 1, "start": 3, "end": 3}]
    first = {"page": 1, "start": 0, "end": 4, "boxes": None}
    assert parse_regions([good, *bad, first]) == [
        SourceRegion(1, 0, 4),
        SourceRegion(2, 5, 9, ((0.1, 0.2, 0.5, 0.3),)),
    ]
    assert parse_regions("no list") == []


def test_regions_tell_repeated_passages_apart() -> None:
    pages = [(1, "Same. x Same. y"), (2, "Same.")]
    kw = {"chunk_text": "Same.", "start": 0, "end": 5, "page_hint": None}
    [span] = locate_quote(pages, regions=[SourceRegion(1, 8, 13)], **kw)
    assert (span.page_number, span.start, span.end) == (1, 8, 13)
    # A region that does not hold the quote, or of an unknown page, is no help.
    assert locate_quote(pages, regions=[SourceRegion(1, 6, 7)], **kw) == []
    assert locate_quote(pages, regions=[SourceRegion(7, 0, 5)], **kw) == []


def pieces(text: str) -> list[str]:
    return [text[a:b] for a, b in sentences(text)]


def test_sentences_ignore_wrapped_lines_and_abbreviations() -> None:
    assert pieces("See No. 5 of\nthe plan. Ask Dr. Smith! ") == [
        "See No. 5 of\nthe plan.",
        "Ask Dr. Smith!",
    ]
    assert pieces("Title\n\n- one\n- two") == ["Title", "- one", "- two"]
    assert pieces("\u4f11\u6687\u4e8c\u5341\u5929\u3002\u75c5\u5047\u5341\u5929\u3002") == [
        "\u4f11\u6687\u4e8c\u5341\u5929\u3002",
        "\u75c5\u5047\u5341\u5929\u3002",
    ]


def test_best_passage_needs_real_support() -> None:
    text = "Rent is 900 euros. Leave is twenty days. Leave must be asked for in time."
    start, end = best_passage(text, "The leave is twenty days.") or (0, 0)
    assert text[start:end] == "Leave is twenty days."
    assert best_passage(text, "Dogs bark loudly at night.") is None
    assert best_passage("", "Leave is twenty days.") is None


def test_best_passage_joins_two_sentences_that_share_the_claim() -> None:
    text = (
        "Filler goes here. The budget is 40000 euros. The deadline is 12 March. More filler text."
    )
    start, end = best_passage(text, "The budget is 40000 euros and the deadline is 12 March.") or (
        0,
        0,
    )
    assert text[start:end] == "The budget is 40000 euros. The deadline is 12 March."


def test_best_passage_is_cut_at_a_word() -> None:
    text = "alpha beta gamma delta epsilon"
    assert best_passage(text, text, max_chars=12) == (0, 10)
    assert best_passage("x" * 30 + " alpha", "x" * 30 + " alpha", max_chars=12) == (0, 12)


def test_chinese_text_is_compared_by_character_pairs() -> None:
    text = "\u516c\u53f8\u5e74\u5047\u4e3a\u4e8c\u5341\u5929\u3002\u529e\u516c\u5ba4\u5728\u67cf\u6797\u3002"
    start, end = best_passage(text, "\u5e74\u5047\u4e3a\u4e8c\u5341\u5929\u3002") or (0, 0)
    assert text[start:end] == "\u516c\u53f8\u5e74\u5047\u4e3a\u4e8c\u5341\u5929\u3002"


def test_fold_keeps_positions() -> None:
    folded = fold("A\ufb01 b")
    assert folded.text == "afib"
    assert folded.source_span(1, 3) == (1, 2)
