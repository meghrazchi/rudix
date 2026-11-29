from __future__ import annotations

from datetime import UTC, datetime

from app.domains.connectors.providers.notion import normalizer as mod
from app.domains.connectors.providers.notion.normalizer import render_blocks_to_text


def _rt(text: str) -> list[dict[str, str]]:
    return [{"plain_text": text}]


def _block(block_type: str, **content: object) -> dict[str, object]:
    return {"type": block_type, block_type: content}


def test_parse_datetime_handles_zulu_naive_and_invalid() -> None:
    assert mod._parse_datetime("2024-01-02T03:04:05.000Z") == datetime(
        2024, 1, 2, 3, 4, 5, tzinfo=UTC
    )
    assert mod._parse_datetime("2024-01-02T03:04:05") == datetime(2024, 1, 2, 3, 4, 5, tzinfo=UTC)
    before = datetime.now(UTC)
    assert mod._parse_datetime("garbage") >= before
    assert mod._parse_datetime(None) >= before


def test_render_every_block_type() -> None:
    blocks = [
        _block("heading_1", rich_text=_rt("H1")),
        _block("heading_3", rich_text=_rt("H3")),
        _block("paragraph", rich_text=_rt("Para")),
        _block("paragraph", rich_text=[]),
        _block("bulleted_list_item", rich_text=_rt("bullet")),
        _block("numbered_list_item", rich_text=_rt("number")),
        _block("toggle", rich_text=_rt("toggle")),
        _block("quote", rich_text=_rt("quoted")),
        _block("callout", rich_text=_rt("note"), icon={"emoji": "!"}),
        _block("callout", rich_text=_rt("plain note")),
        _block("code", rich_text=_rt("print(1)"), language="python"),
        _block("table_row", cells=[_rt("a"), _rt("b")]),
        _block("divider"),
        _block("child_page", title="Sub page"),
        _block("child_database", title="Sub db"),
        _block("child_page", title=""),
        _block("unknown_type", rich_text=_rt("ignored")),
    ]
    text = render_blocks_to_text(blocks)
    assert text.splitlines() == [
        "# H1",
        "### H3",
        "Para",
        "- bullet",
        "1. number",
        "> toggle",
        "| quoted",
        "! note",
        "plain note",
        "```python",
        "print(1)",
        "```",
        "| a | b |",
        "---",
        "[Page: Sub page]",
        "[Database: Sub db]",
    ]


def test_render_children_are_indented_and_depth_capped() -> None:
    nested = _block("paragraph", rich_text=_rt("leaf"))
    for level in range(7):
        nested = {
            **_block("paragraph", rich_text=_rt(f"level{level}")),
            "_children": [nested],
        }
    lines = render_blocks_to_text([nested]).splitlines()
    assert lines[0] == "level6"
    assert lines[1] == "  level5"
    # children beyond depth 5 are not rendered
    assert not any("leaf" in line for line in lines)
    assert max(len(line) - len(line.lstrip()) for line in lines) == 10
