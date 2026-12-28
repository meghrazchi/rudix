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


def test_database_without_a_public_url_gets_a_canonical_notion_link() -> None:
    from uuid import uuid4

    db_id = "db11db11-db11-db11-db11-db11db11db11"
    item = mod.normalize_database(
        {
            "id": db_id,
            "url": "",
            "title": _rt("Tasks"),
            "parent": {"type": "workspace", "workspace": True},
            "created_time": "2024-01-01T10:00:00.000Z",
            "last_edited_time": "2024-06-01T12:00:00.000Z",
            "properties": {},
        },
        organization_id=uuid4(),
        connection_id=uuid4(),
        external_source_id=None,
        workspace_id="ws",
        sync_version=1,
    )
    assert item.source_url == "https://www.notion.so/db11db11db11db11db11db11db11db11"
    assert item.title == "Tasks"


def test_file_block_with_a_non_http_url_falls_back_to_the_page_url() -> None:
    from uuid import uuid4

    block = {
        "id": "blk-1",
        "type": "file",
        "file": {"name": "report.pdf", "file": {"url": "s3://bucket/report.pdf"}},
    }
    item = mod.normalize_file_block(
        block,
        page_id="page-1",
        page_url="https://www.notion.so/page1",
        organization_id=uuid4(),
        connection_id=uuid4(),
        external_source_id=None,
        sync_version=1,
    )
    assert item.source_url == "https://www.notion.so/page1"
    assert item.title == "report.pdf"


def test_blocks_and_titles_without_text_leave_no_line() -> None:
    kinds = (
        "heading_1",
        "paragraph",
        "numbered_list_item",
        "toggle",
        "quote",
        "callout",
        "code",
        "table_row",
        "child_page",
        "child_database",
    )
    blocks: list[dict[str, object]] = [{"type": kind, kind: {}} for kind in kinds]
    blocks.append({"type": "column", "_children": [{"type": "paragraph"}]})
    assert render_blocks_to_text(blocks) == ""
    names = {"Due": {"type": "date"}, "Name": {"type": "title", "title": []}}
    untitled = {"id": "p1", "properties": names}
    assert mod.extract_page_title(untitled) == "p1"
