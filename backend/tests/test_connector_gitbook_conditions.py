"""GitBook connector: blocks that only some visitors see are not part of the text."""

from __future__ import annotations

import time

import pytest

from app.domains.connectors.providers.gitbook.conditions import without_conditional_blocks
from app.domains.connectors.providers.gitbook.normalizer import page_text


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("plain", "plain"),
        ("a\n{% hint %}\nb\n{% endhint %}\n", "a\n{% hint %}\nb\n{% endhint %}\n"),
        ("a\n\n{% if visitor.claims.x %}\nb\n\nc\n{% endif %}\n\nd\n", "a\n\n\nd\n"),
        ("a {% if x %}b{% endif %} c", "a  c"),
        ("{% if x %}\n{% if y %}\nb\n{% endif %}\nc\n{% endif %}\nd", "d"),
        ("{% if x %}\nb\n{% else %}\nc\n{% endif %}\nd", "d"),
        ("a{% if x %}\nb\n{% endif %}\nc", "a\nc"),
        ("> {% if x %}\n> b\n> {% endif %}\n", "> \n"),
        # Never closed, and tags without an end.
        ("a\n{% if x %}\nb", "a\n"),
        ("a {% if x\nb {% if y\n", "a "),
        ("a\n{% endif %}b {% endif", "a\nb "),
        # A condition over a page of code, and one shown in code.
        ("{% if x %}\n```\n{% endif %}\nb\n```\nc\n{% endif %}\nd", "d"),
        ("```liquid\n{% if x %}\n```\n{% if y %}\nb\n{% endif %}", "```liquid\n{% if x %}\n```\n"),
        ("* ~~~\n  {% if x %}\n  ~~~\nb", "* ~~~\n  {% if x %}\n  ~~~\nb"),
        ("write `{% if x %}` here", "write `{% if x %}` here"),
        ("`a` {% if x %}b", "`a` "),
        ("```one line``` {% if x %}\nb", "```one line``` "),
        # A code block that never ends hides no condition.
        ("```\na\n{% if x %}\nb\n{% endif %}\nc", "```\na\nc"),
    ],
)
def test_conditional_blocks_are_left_out(text: str, left: str) -> None:
    assert without_conditional_blocks(text) == left


def test_the_text_of_a_page_has_no_conditional_block() -> None:
    record = {"title": "T", "markdown": "all\n{% if visitor.claims.staff %}\nstaff\n{% endif %}\n"}
    assert page_text(record, "") == "T\n\nall\n"


@pytest.mark.parametrize(
    "part", ["{% if ", "{% if x %}", "`{% endif", "{%", "```\n{% if x\n", "> * "]
)
def test_long_hostile_text_is_read_in_one_go(part: str) -> None:
    begun = time.perf_counter()
    without_conditional_blocks("{%" + part * 200_000)
    assert time.perf_counter() - begun < 5
