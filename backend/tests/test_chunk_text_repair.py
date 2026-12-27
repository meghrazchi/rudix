"""Text repairs, sentence boundaries, and source ranges used by structured chunking."""

from __future__ import annotations

import pytest

from app.domains.documents.chunking.sentences import split_sentences
from app.domains.documents.chunking.source_map import (
    MAX_BOXES_PER_PAGE,
    PageBoxes,
    Span,
    source_regions,
    split_span,
)
from app.domains.documents.chunking.text_repair import (
    continue_text,
    hyphen_vocabulary,
    join_lines,
    line_width,
    repair_characters,
)


def _join(*lines: str, known: tuple[str, ...] = ()) -> str:
    return join_lines(lines, width=max(map(len, lines)), hyphenated=frozenset(known))


def test_characters_are_repaired_and_the_persian_joiner_stays() -> None:
    assert repair_characters("ef\ufb01cient\u00ad \ufeffpump") == "efficient pump"
    assert repair_characters("\ufefb") == "\u0644\u0627"
    assert repair_characters("\u0645\u06cc\u200c\u0631\u0648\u062f") == (
        "\u0645\u06cc\u200c\u0631\u0648\u062f"
    )


def test_wrapped_and_hyphenated_lines_are_joined() -> None:
    assert _join("The mainte-", "nance interval is 88", "") == "The maintenance interval is 88"
    assert _join("the long-", "term plan", known=("long-term",)) == "the long-term plan"
    assert _join("Ein-", "und Ausgang") == "Ein- und Ausgang"
    # A short line ended on purpose; a full one was wrapped by the page.
    assert _join("Main Street 5", "12345 Town, a much longer line than the first") == (
        "Main Street 5\n12345 Town, a much longer line than the first"
    )
    assert _join("This line fills the page width here", "Next words") == (
        "This line fills the page width here Next words"
    )
    assert continue_text("must be paid with-", "in 30 days") == "must be paid within 30 days"


def test_hyphen_vocabulary_is_only_built_when_a_line_ends_in_a_hyphen() -> None:
    assert hyphen_vocabulary(["a long-term plan"]) == frozenset()
    assert hyphen_vocabulary(["a Long\u2010term plan", "a mainte-\nnance"]) == {"long-term"}
    assert line_width("ab\nabcd") == 4


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("It is 3.5 bar. Check it.", ["It is 3.5 bar.", "Check it."]),
        ("See Dr. Lee. Then go!  Now?", ["See Dr. Lee.", "Then go!", "Now?"]),
        (
            "Am 31. M\u00e4rz endet es. Danach nicht.",
            ["Am 31. M\u00e4rz endet es.", "Danach nicht."],
        ),
        ("Von J. P. Meier. Neu.", ["Von J. P. Meier.", "Neu."]),
        ("Wait... More text", ["Wait...", "More text"]),
        ("yes. and no", ["yes. and no"]),
        ("One\nTwo", ["One", "Two"]),
        (
            "\u0622\u06cc\u0627\u061f \u0628\u0644\u0647",
            ["\u0622\u06cc\u0627\u061f", "\u0628\u0644\u0647"],
        ),
        ("\u4e00\u3002\u4e8c", ["\u4e00\u3002", "\u4e8c"]),
        (". Start", [".", "Start"]),
        ("", []),
    ],
)
def test_sentences(text: str, expected: list[str]) -> None:
    assert split_sentences(text) == expected


def test_parts_of_a_repaired_block_keep_their_source_range() -> None:
    source = "xx The mainte-\nnance is due. It is ef\ufb01cient."
    span = Span(1, 3, len(source))
    first, second = split_span(span, source, ["The maintenance is due.", "It is efficient."])
    assert source[first.start : first.end] == "The mainte-\nnance is due."
    assert source[second.start : second.end] == "It is ef\ufb01cient."
    # Nothing to locate: the whole range.
    assert split_span(span, source, ["---"]) == [span]
    assert split_span(Span(1, 0, 2), source, ["xx", "more"])[1] == Span(1, 0, 2)


def test_boxes_are_found_by_letters_and_bad_ones_are_skipped() -> None:
    text = "Heading\n\nFirst line,  second line"
    boxes = PageBoxes(
        text,
        [
            {"text": "Heading", "bbox": [0.1, 0.1, 0.5, 0.12]},
            {"text": "not on the page", "bbox": [0, 0, 1, 1]},
            {"text": "", "bbox": [0, 0, 1, 1]},
            {"text": "First", "bbox": [0.1, "x", 0.2, 0.3]},
            {"text": "First", "bbox": [0.5, 0.2, 0.1, 0.3]},
            {"text": "First", "bbox": None},
            {"text": "First line, second line", "bbox": [0.1, 0.2, 1.4, 0.3]},
        ],
    )
    assert boxes.within(0, 7) == [[0.1, 0.1, 0.5, 0.12]]
    assert boxes.within(9, 12) == [[0.1, 0.2, 1.0, 0.3]]


def test_source_regions_have_one_entry_per_page() -> None:
    boxes = {1: PageBoxes("abc def", [{"text": "abc", "bbox": [0, 0, 0.5, 0.5]}])}
    regions = source_regions([Span(1, 0, 2), Span(1, 1, 7), Span(2, 5, 9)], boxes)
    assert regions == [
        {"page": 1, "start": 0, "end": 7, "boxes": [[0.0, 0.0, 0.5, 0.5]]},
        {"page": 2, "start": 5, "end": 9, "boxes": []},
    ]


def test_many_boxes_become_their_outline() -> None:
    words = [f"w{number:02d}" for number in range(MAX_BOXES_PER_PAGE + 1)]
    text = " ".join(words)
    blocks = [
        {"text": word, "bbox": [at / 100, 0.1, at / 100 + 0.01, 0.2]}
        for at, word in enumerate(words)
    ]
    (region,) = source_regions([Span(1, 0, len(text))], {1: PageBoxes(text, blocks)})
    assert region["boxes"] == [[0.0, 0.1, 0.41, 0.2]]
