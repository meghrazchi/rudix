"""Names, versions, numbers and links of documents, and what a sentence says about one."""

from __future__ import annotations

import re

import pytest

from app.domains.documents.extraction.document_names import (
    canonical_url,
    identifiers_in,
    shared_sentences,
    version_of_name,
)
from app.domains.documents.extraction.reference_extractor import Mention, find_mentions
from app.domains.documents.extraction.reference_intent import intent_of
from app.domains.documents.extraction.title_phrases import title_phrases, title_start
from app.domains.graph.services.link_keys import (
    LinkKey,
    SourceItem,
    key_hash,
    mention_keys,
    metadata_mentions,
    name_keys,
    own_identifiers,
    titles_of,
)
from app.models.document_relation import LinkKind, LinkRole

PATTERNS = [re.compile(r"\b[A-Z][A-Z0-9]{1,9}-\d{1,7}\b")]


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("Travel Policy v1", "Travel Policy v2 (1)"),
        ("Travel-Policy_v1.9", "Travel Policy v1.10"),
        ("Plan draft", "Plan final"),
        ("Plan v2 draft", "Plan v2"),
        ("Richtlinie Version 1", "Richtlinie Version 2 Kopie"),
        ("سياسة الإصدار 1", "سياسة الإصدار 2"),
        ("راهنما نسخه 1", "راهنما نسخه 2"),
    ],
)
def test_versions_of_one_name_share_a_family_and_sort(older: str, newer: str) -> None:
    first, second = version_of_name(older), version_of_name(newer)
    assert first.family == second.family
    assert first.order < second.order


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Report Q1 2025", "Report Q2 2025"),
        ("Budget 2024", "Budget 2025"),
        ("Apollo 11", "Apollo 13"),
        ("Contract A", "Contract B"),
    ],
)
def test_periods_and_numbers_are_not_versions(one: str, other: str) -> None:
    assert version_of_name(one).family != version_of_name(other).family
    assert version_of_name(one).order == ()


def test_a_name_that_is_only_a_version_keeps_its_words() -> None:
    assert version_of_name("v2").family == "v2"
    assert not version_of_name("final draft").numbered


def test_identifiers_leave_out_standards_and_periods() -> None:
    text = "PO-4711, ISO-27001, PO-4711, SHA-256, Q1-2025 and OPS-12"
    assert identifiers_in(text, PATTERNS) == ["PO-4711", "OPS-12"]


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("https://docs.example.com/document/d/abc/edit#h", "https://docs.example.com/document/d/abc/view"),
        ("https://www.example.com/a", "https://example.com/a/"),
        ("https://github.example/o/r/pull/7", "https://github.example/o/r/issues/7"),
        (
            "https://www.notion.so/team/Plan-0123456789abcdef0123456789abcdef",
            "https://notion.so/0123456789abcdef0123456789abcdef",
        ),
        ("https://e.test/p?pageId=4&token=x", "https://e.test/p?pageid=4"),
    ],
)  # fmt: skip
def test_links_to_one_item_have_one_key(one: str, other: str) -> None:
    assert canonical_url(one) == canonical_url(other) is not None


def test_links_that_differ_or_are_no_links() -> None:
    assert canonical_url("https://e.test/a") != canonical_url("https://e.test/b")
    assert canonical_url("mailto:a@b.c") is None


def test_shared_sentences() -> None:
    a = ["The first long sentence. The second long sentence."]
    b = ["The first long sentence! Another long sentence."]
    assert shared_sentences(a, b) == 0.5
    assert shared_sentences(a, ["short"]) is None


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        ('This guide replaces "X Guide".', "replaces"),
        ("Superseded by “X Guide” since May.", "replaced_by"),
        ('Amendment to "X Guide"', "amends"),
        ('It replaces the old one. See "X Guide".', None),
        ('See "X Guide". It replaces another text.', None),
        ("Diese Richtlinie ersetzt „X Guide“.", "replaces"),
        ("Ersetzt durch „X Guide“.", "replaced_by"),
        ("Avenant au « X Guide »", "amends"),
        ('Amendment no. 3 to the "X Guide"', "amends"),
        ("Diese Regel wird durch die „X Guide“ ersetzt.", "replaced_by"),
        ("Dieser Text wird durch die „X Guide“ ergänzt.", None),
        ("Ce guide annule et remplace le « X Guide ».", "replaces"),
        ("Este manual ha sido sustituido por la “X Guide”.", "replaced_by"),
        ("تحل هذه السياسة محل «X Guide».", "replaces"),
        ("این نسخه به جای «X Guide» منتشر شد.", "replaces"),
        ("«X Guide» جایگزین این سند شده است.", "replaced_by"),
        # Somebody or something else replaces, or the name does not follow the verb.
        ("Policy A replaces “X Guide”.", None),
        ("She replaces Tom, who wrote “X Guide”.", None),
        ("The new pump replaces the old one, as the “X Guide” shows.", None),
    ],
)
def test_intent_is_read_from_the_same_sentence(text: str, intent: str | None) -> None:
    start = text.index("X Guide")
    assert intent_of(text, start - 1, start + 8) == intent


def test_mentions_carry_quotes_files_and_intents() -> None:
    text = (
        "Dieses Dokument ersetzt „Alte Regel“.\nSiehe Anhang (Mein Plan 3.xlsx) und "
        "https://e.test/x/report.pdf oder a@b.pdf. See Handbook for it. See Security rules."
    )
    found = {(m.kind, m.value, m.intent) for m in find_mentions(text, PATTERNS)}
    assert ("name", "Alte Regel", "replaces") in found
    files = [m for m in find_mentions(text, PATTERNS) if m.kind == "file"]
    assert len(files) == 1 and "Mein Plan 3.xlsx" in list(files[0].phrases())
    names = {p for m in find_mentions(text, PATTERNS) if not m.exact and m.kind == "name"
             for p in m.phrases()}  # fmt: skip
    assert "Handbook" in names and "Security" not in names


def _prose(text: str) -> dict[str, list[str]]:
    return {start: list(mention.phrases()) for start, mention in title_phrases(text)}


def test_titles_in_plain_prose_need_capitals() -> None:
    found = _prose("Costs follow the Travel Expense Guide of 2026, and Müller agrees.")
    assert "Travel Expense Guide" in found["travel expense"]
    assert found["costs follow"][-1] == "Costs follow the Travel"
    assert "müller agrees" in found and "guide of" in found
    # A sentence may open with any capitalized word: one more capital is needed.
    assert _prose("Customer service is open.")["customer service"] == []
    assert _prose("- Customer Service is open.")["customer service"] == [
        "Customer Service is open",
        "Customer Service is",
        "Customer Service",
    ]
    assert _prose("our customer service. مرحبا بكم. Alone") == {}
    # Other punctuation ends a phrase, one line break does not.
    assert _prose("the Travel\nGuide (Part") == {"travel guide": ["Travel Guide"]}
    assert (title_start("Travel-Guide_v2"), title_start("Guide")) == ("travel guide", None)


@pytest.mark.parametrize("limit", [1, 2, 3, 4, 5])
def test_mentions_stop_at_the_limit(limit: int) -> None:
    text = 'https://e.test/a "Quoted Title" see Other Title. In notes.txt and PO-4711 and PO-4712'
    assert len(find_mentions(text, PATTERNS, limit=limit)) == limit


def _item(title: str = "OPS-7: Login fails", **metadata: object) -> SourceItem:
    return SourceItem(title, "https://t.example/browse/OPS-7", metadata)


def test_name_keys_cover_file_title_family_number_and_link() -> None:
    keys = name_keys("Policy v2.pdf", "https://files.example/p", None, PATTERNS)
    assert LinkKey(LinkRole.name, LinkKind.family, key_hash(LinkKind.family, "policy")) in keys
    assert {key.kind for key in keys} == {
        LinkKind.filename,
        LinkKind.document_title,
        LinkKind.title_start,
        LinkKind.family,
        LinkKind.url,
    }
    item = _item(issue_key="OPS-7")
    keys = name_keys("OPS-7_ Login fails.txt", None, item, PATTERNS)
    assert [key.label for key in keys if key.kind is LinkKind.identifier] == ["OPS-7"]
    # Even a name without a word has a key, so the repair task does not visit it again.
    assert {key.kind for key in name_keys("!!!.pdf", None, None, PATTERNS)} == {LinkKind.filename}


def test_titles_and_identifiers_of_an_item() -> None:
    assert titles_of("a.pdf", _item("a.pdf")) == ["a"]
    assert titles_of("x.txt", _item("Quarter plan.docx")) == ["x", "Quarter plan"]
    assert own_identifiers("x.txt", _item(issue_key=5), PATTERNS) == ["OPS-7"]


def test_mention_keys_and_source_links() -> None:
    item = _item(
        links=["blocks OPS-8", " ", 4],
        parent_key="OPS-1",
        references=["owner/repo#12", "nothing"],
    )
    mentions = metadata_mentions(item, PATTERNS)
    assert [m.value for m in mentions] == [
        "OPS-8",
        "OPS-1",
        "https://t.example/owner/repo/issues/12",
    ]
    assert mentions[0].anchor == "blocks OPS-8"
    keys = mention_keys([*mentions, Mention("url", "mailto:x"), Mention("name", "Travel Policy")])
    assert {key.kind for key in keys} == {
        LinkKind.identifier,
        LinkKind.url,
        LinkKind.filename,
        LinkKind.document_title,
    }
    assert all(key.role is LinkRole.mention for key in keys)
    file_only = mention_keys([Mention("file", "see Plan.pdf"), Mention("name", "!!!", exact=True)])
    assert {key.kind for key in file_only} == {LinkKind.filename}
