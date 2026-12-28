"""The sentences of an answer as a reader sees them."""

from __future__ import annotations

import pytest

from app.domains.chat.services.answer_sentences import (
    segment_at,
    segments,
    sentence_key,
    utf16_length,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("One. Two! Three?", ["One.", "Two!", "Three?"]),
        ("It costs 3.50 EUR. Dr. Keller signs.", ["It costs 3.50 EUR.", "Dr. Keller signs."]),
        (
            "Trips to the U.S. need approval, e.g. for fairs. In the U.S. The rate is 74.",
            ["Trips to the U.S. need approval, e.g. for fairs.", "In the U.S.", "The rate is 74."],
        ),
        (
            "Die 2. Klasse reicht. Am 3. Mai gilt z. B. nichts. Max. 5 Tage.",
            ["Die 2. Klasse reicht.", "Am 3. Mai gilt z. B. nichts.", "Max. 5 Tage."],
        ),
        ("Es gilt ab 1. Januar. Punkt 7. Danach nicht.", None),
        ("مرخصی ۲۶ روز است. جمعه تعطیل است؟ بله.", None),
        ("خلال ١٤ يوما. هل يمكن؟ نعم.", None),
        ("今日は休みです。明日は働きます。", None),
        ('He said "go." Then left.', ['He said "go."', "Then left."]),
        ("**Bold end.** Next.", ["**Bold end.", "Next."]),
        ("Ends in **bold**", ["Ends in **bold**"]),
        ("**Read this:**", ["**Read this:"]),
        ("- [ ] First\n2) Second. Part\n> Quote", ["First", "Second.", "Part", "Quote"]),
        ("Use `a. B` now. Ok", ["Use `a. B` now.", "Ok"]),
        ("***\n\n---\n!!!", []),
    ],
)
def test_sentences(text: str, expected: list[str] | None) -> None:
    found = [text[item.start : item.end] for item in segments(text)]
    if expected is not None:
        assert found == expected
    else:
        assert len(found) >= 2
        assert "".join(found).replace(" ", "") == text.replace(" ", "")


def test_headings_tables_and_code() -> None:
    text = (
        "## Prices\n\n| Plan | Price |\n|---|---|\n| Team | 19.90 |\n|  |\n\n"
        "```sh\nrun a. Then b.\n```\nDone.\n|---|\n~~~\nopen"
    )
    found = [(item.kind, text[item.start : item.end]) for item in segments(text)]
    assert found == [
        ("heading", "Prices"),
        ("heading", "Plan | Price"),
        ("row", "Team | 19.90"),
        ("code", "```sh\nrun a. Then b.\n```"),
        ("text", "Done."),
    ]


def test_segment_at_and_key() -> None:
    text = "One. **Two.** Three"
    found = segments(text)
    assert [segment_at(found, position) for position in (0, 4, 13, 19)] == [None, 0, 1, 2]
    assert sentence_key("- **Two  words.**") == "- Two words"
    assert sentence_key("«بله؟»") == "«بله"


def test_utf16_length() -> None:
    assert [utf16_length(text) for text in ("abc", "🚀a", "سلام")] == [3, 3, 4]
