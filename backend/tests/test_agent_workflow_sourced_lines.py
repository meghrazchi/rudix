"""What a report section keeps when some of its lines have no source."""

from __future__ import annotations

from app.domains.agents.services.workflows.sourced_lines import keep_sourced


def _sources(body: str, *texts: str) -> list[dict[str, object]]:
    found = []
    for text in texts:
        start = len(body[: body.index(text)].encode("utf-16-le")) // 2
        end = start + len(text.encode("utf-16-le")) // 2
        found.append({"start": start, "end": end, "citation_numbers": [1]})
    return found


def _kept(body: str, *texts: str) -> tuple[str, int]:
    text, sources, removed = keep_sourced(body, _sources(body, *texts))
    units = text.encode("utf-16-le")
    places = [
        units[item["start"] * 2 : item["end"] * 2].decode("utf-16-le")  # type: ignore[operator]
        for item in sources
    ]
    assert places == list(texts), "a source moved away from its sentence"
    return text, removed


def test_a_line_without_a_source_goes_and_the_others_keep_their_place() -> None:
    body = "- One \U0001f3d6.\n- Made up \U0001f3d6.\n- Two.\n"
    assert _kept(body, "One \U0001f3d6.", "Two.") == ("- One \U0001f3d6.\n- Two.", 1)


def test_a_line_with_one_sourced_sentence_stays_whole() -> None:
    assert _kept("- One. And more.", "One.") == ("- One. And more.", 0)


def test_a_question_goes_with_its_answer() -> None:
    body = "**A?**\n\n- Yes.\n\n**B?**\n\n- No.\n\n**C?**"
    assert _kept(body, "Yes.") == ("**A?**\n\n- Yes.", 1)
    assert _kept(body, "No.") == ("**B?**\n\n- No.", 1)


def test_a_label_stays_with_what_follows_it() -> None:
    body = "- Tasks:\n  - Open.\n  - Made up.\n- Others:\n  - Nothing."
    assert _kept(body, "Open.") == ("- Tasks:\n  - Open.", 2)


def test_the_parent_of_a_nested_list_stays() -> None:
    body = "- Parent\n  - Child.\n- Next\n- Last."
    assert _kept(body, "Child.", "Last.") == ("- Parent\n  - Child.\n- Last.", 1)


def test_a_table_stays_or_goes_as_a_whole() -> None:
    table = "| Rule | Days |\n| --- | --- |\n| Remote | 2 |"
    assert _kept(f"{table}\n\nMade up.", "| Remote | 2 |") == (table, 1)
    assert _kept(f"{table}\n\nTrue.", "True.") == ("True.", 0)


def test_nothing_is_left_without_any_source() -> None:
    assert _kept("- Made up.\n- This too.") == ("", 2)
