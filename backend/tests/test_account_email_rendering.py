"""Every email in every language, as HTML and as plain text, also with hostile names."""

from __future__ import annotations

import json
import re
import string
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from app.core.config import settings
from app.domains.email import safe_text
from app.domains.email.account import texts as words
from app.domains.email.account.catalog import (
    ACCOUNT_TEMPLATES,
    MANDATORY_EVENTS,
    MESSAGES,
    OPTIONAL_EVENTS,
    message_name,
)
from app.domains.email.samples import sample_context
from app.domains.email.services.plain_text import html_to_text
from app.domains.email.services.template_service import EMAIL_TEMPLATE_ALLOWLIST, render_email

BASE = "http://localhost:3000"
HOSTILE = '<script>alert(1)</script>"\r\nBcc: x@evil.test'
NAME_KEYS = ("org_name", "recipient_name", "actor_name", "member_name", "key_name", "inviter_name")


@pytest.fixture(autouse=True)
def _frontend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_base_url", BASE)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.hrefs: list[str] = []
        self.tags: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        if tag == "a":
            self.hrefs.append(dict(attrs).get("href") or "")


def _links(html: str) -> _Links:
    parser = _Links()
    parser.feed(html)
    return parser


@pytest.mark.parametrize("language", words.LANGUAGES)
@pytest.mark.parametrize("template", EMAIL_TEMPLATE_ALLOWLIST)
def test_every_template_renders_in_every_language(template: str, language: str) -> None:
    email = render_email(template, sample_context(template), language=language)
    page = _links(email.html)
    assert email.subject and "\n" not in email.subject
    assert "None" not in email.html and "None" not in email.text
    assert not re.search(r"[{}]", email.text)
    assert "<" not in email.text
    assert not {"img", "script", "link", "iframe"} & set(page.tags)
    assert all(href.startswith((BASE, "mailto:")) for href in page.hrefs)
    name = message_name(template)
    if name is None:
        return
    # One action, the same in both forms, and the direction of the language.
    direction = "rtl" if language in words.RIGHT_TO_LEFT else "ltr"
    assert f'lang="{language}"' in email.html and f'dir="{direction}"' in email.html
    button = MESSAGES[name].path is not None or MESSAGES[name].token_link
    actions = set(page.hrefs) - {BASE}  # the name of the product at the top leads to the app
    assert len(actions) == (1 if button else 0)
    assert all(href in email.text for href in actions)
    assert words.texts(language)["reasons"][MESSAGES[name].reason] in email.text


@pytest.mark.parametrize("language", ["en", "ar"])
@pytest.mark.parametrize("name", MESSAGES)
def test_hostile_values_stay_text(name: str, language: str) -> None:
    context: dict[str, Any] = {
        **sample_context(f"{name}.html"),
        **dict.fromkeys(NAME_KEYS, HOSTILE),
        "role": "<b>boss</b>",
        "old_role": "<b>boss</b>",
        "new_role": "<b>boss</b>",
        "occurred_at": "<b>now</b>",
        "action_url": "https://evil.test/reset",
        "accept_url": f"{BASE}.evil.test/accept",
    }
    email = render_email(f"{name}.html", context, language=language)
    assert "<script" not in email.html and "<b>" not in email.html
    assert "evil.test" not in email.html and "evil.test" not in email.text
    assert "\n" not in email.subject and "\r" not in email.subject


@pytest.mark.parametrize("name", MESSAGES)
def test_missing_values_fall_back_to_neutral_words(name: str) -> None:
    email = render_email(f"{name}.html", {})
    assert "None" not in email.text
    assert email.text.splitlines()[2] == "Hello,"


def test_a_name_that_is_a_link_or_address_is_not_shown() -> None:
    for value in ("https://evil.test", "www.evil.test", "a@evil.test", "evil.test/login", " \n "):
        assert safe_text.safe_name(value) is None
    assert safe_text.safe_name("Dr. Jane O'Neil") == "Dr. Jane O'Neil"
    assert safe_text.safe_name("x" * 200) == "x" * 79 + "…"
    # A plain domain is a common organization name: shown, but no mail program links it.
    email = render_email("role_changed.html", {"org_name": "Example.com"})
    assert f"Example.{safe_text.WORD_JOINER}com" in email.text
    assert email.subject == "Your role in Example.com changed"


def test_header_text_cannot_start_a_new_header() -> None:
    assert safe_text.header_text("Hello\r\nBcc: x@evil.test") == "Hello Bcc: x@evil.test"
    assert safe_text.header_text("\u202eabc") == "abc"


def test_only_links_to_the_own_frontend_pass() -> None:
    assert safe_text.own_link(f"{BASE}/x#token=1") == f"{BASE}/x#token=1"
    assert safe_text.own_link(BASE) == BASE
    for value in ("https://evil.test", f"{BASE}.evil.test/", f"{BASE}/a\nb", 5, None):
        assert safe_text.own_link(value) is None
    html = render_email("upload_failure.html", {"document_url": "https://evil.test/d"}).html
    assert "evil.test" not in html


def test_recipient_must_be_one_address() -> None:
    assert safe_text.is_single_address("a@example.com")
    for value in ("a@example.com, b@example.com", "A <a@example.com>", "a@example.com\nBcc: b@c.d"):
        assert not safe_text.is_single_address(value)


def test_provider_error_hides_the_recipient() -> None:
    assert (
        safe_text.provider_error("No box for A@Example.com", recipient="a@example.com")
        == "No box for [recipient]"
    )


def test_tasks_queued_by_the_previous_release_still_render() -> None:
    url = f"{BASE}/accept-invite?token=abc"
    email = render_email(
        "invite.html",
        {"org_name": "ACME", "inviter_name": None, "role": "member", "accept_url": url},
        subject="You're invited to join ACME on Rudix",
    )
    assert email.subject == "You're invited to join ACME on Rudix"
    assert url in email.html and url in email.text
    assert "An administrator invited you to join ACME" in email.text
    assert "is valid for" not in email.text


@pytest.mark.parametrize(
    ("context", "expected"),
    [
        ({"expiry_minutes": 30}, "valid for 30 minutes"),
        ({"expiry_minutes": 1}, "valid for 1 minute."),
        ({"expiry_hours": 24}, "valid for 24 hours"),
        ({"expiry_hours": 168}, "valid for 7 days"),
        ({"expiry_hours": "24"}, None),
    ],
)
def test_how_long_a_link_lasts(context: dict[str, Any], expected: str | None) -> None:
    text = render_email("invite.html", {"action_url": f"{BASE}/a", **context}).text
    assert (expected in text) if expected else ("valid for" not in text)


def test_plural_forms_and_languages() -> None:
    assert [words.duration("ar", n * 60) for n in (1, 2, 3, 11)] == [
        words.texts("ar")["duration"]["hours"][form].format(n=n)
        for form, n in (("one", 1), ("two", 2), ("few", 3), ("other", 11))
    ]
    assert words.language_of("de-AT") == "de"
    assert words.language_of("xx") is None and words.language_of(7) is None
    assert words.language_of_preferences('{"language": "fa"}') == "fa"
    for stored in (None, "", "{broken", "[1]", "{}"):
        assert words.language_of_preferences(stored) is None
    assert render_email("role_changed.html", {}, language="xx").subject.startswith("Your role")


def test_custom_role_keeps_its_name() -> None:
    context = {"old_role": "member", "new_role": "Team lead"}
    text = render_email("role_changed.html", context, language="de").text
    assert "Neue Rolle: Team lead" in text and "Bisherige Rolle: Mitglied" in text


def _shape(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _shape(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_shape(item) for item in value]
    return sorted(field for _, field, _, _ in string.Formatter().parse(value) if field)


def test_all_languages_have_the_same_texts_and_placeholders() -> None:
    folder = Path(words.__file__).parent / "locales"
    english = json.loads((folder / "en.json").read_text("utf-8"))
    assert set(english["messages"]) == set(MESSAGES)
    durations = english.pop("duration")
    for language in words.LANGUAGES[1:]:
        loaded = json.loads((folder / f"{language}.json").read_text("utf-8"))
        assert set(loaded.pop("duration")) == set(durations)
        for key in english:
            if key != "messages":
                assert _shape(loaded[key]) == _shape(english[key]), (language, key)
        for name, message in english["messages"].items():
            other = loaded["messages"][name]
            assert set(other) == set(message), (language, name)
            # A name may stand in another sentence, but it must not get lost.
            found = {field for part in _fields(other) for field in part}
            assert found == {field for part in _fields(message) for field in part}, (language, name)
            assert "\u2014" not in json.dumps(other, ensure_ascii=False)


def _fields(message: dict[str, Any]) -> list[list[str]]:
    parts = [message["subject"], message["title"], *message["body"]]
    return [_shape(part) for part in parts]


def test_catalogue_covers_optional_and_mandatory() -> None:
    assert {event.value for event in OPTIONAL_EVENTS} == {"invitation_accepted", "account_welcome"}
    assert not OPTIONAL_EVENTS & MANDATORY_EVENTS
    assert len(ACCOUNT_TEMPLATES) == len(MESSAGES)


def test_plain_text_of_html() -> None:
    html = (
        "<head><title>t</title><style>a{}</style></head><h1>Title</h1><p>One  <a href='u'>two</a>"
        "<a>bare</a></p><ul><li>x</li></ul><table><tr><td>a</td><td>b</td></tr></table>&amp;"
    )
    assert html_to_text(html) == "Title\n\nOne two (u)bare\n\n- x\n\na b\n\n&\n"
