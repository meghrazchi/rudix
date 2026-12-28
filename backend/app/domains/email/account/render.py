"""Build one account email: subject, HTML, and plain text from the same content."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.domains.email.account.catalog import MESSAGES, MessageSpec
from app.domains.email.account.texts import (
    DEFAULT_LANGUAGE,
    RIGHT_TO_LEFT,
    duration,
    language_of,
    role_label,
    texts,
)
from app.domains.email.safe_text import frontend_url, own_link, safe_name, without_links

_FIRST_STRONG_ISOLATE, _POP_ISOLATE = "\u2068", "\u2069"
_LOCK_MINUTES = 15


@dataclass(frozen=True)
class AccountMessage:
    """What the layouts print; every string is plain text, the layouts escape it."""

    subject: str
    language: str
    direction: str
    title: str
    greeting: str
    paragraphs: list[str]
    facts: list[tuple[str, str]] = field(default_factory=list)
    action_label: str | None = None
    action_url: str | None = None
    link_help: str | None = None
    expiry: str | None = None
    note: str | None = None
    reason: str = ""


class _Values:
    """The values of one message, cleaned, with a neutral word where one is missing."""

    def __init__(self, language: str, context: Mapping[str, object]) -> None:
        self._context = context
        self._words = texts(language)
        self._language = language
        self._isolate = language in RIGHT_TO_LEFT

    def _name(self, *keys: str) -> str | None:
        for key in keys:
            name = safe_name(self._context.get(key))
            if name is not None:
                return name
        return None

    def _role(self, *keys: str) -> str | None:
        for key in keys:
            if self._context.get(key):
                return role_label(self._language, self._context[key])
        return None

    def fact(self, key: str) -> str | None:
        match key:
            case "organization":
                return self._name("org_name")
            case "actor":
                return self._name("actor_name", "inviter_name")
            case "member":
                return self._name("member_name")
            case "role" | "old_role" | "new_role":
                return self._role(key)
            case "key_name":
                return self._name("key_name")
            case _:
                moment = safe_name(self._context.get("occurred_at"))
                return f"{moment} UTC" if moment else None

    def recipient(self) -> str | None:
        return self._name("recipient_name")

    def shown(self, value: str) -> str:
        """In the body: no accidental links, and names do not disturb right-to-left text."""
        text = without_links(value)
        return f"{_FIRST_STRONG_ISOLATE}{text}{_POP_ISOLATE}" if self._isolate else text

    def words(self, *, body: bool) -> dict[str, str]:
        fallback: dict[str, str] = self._words["fallback"]
        found = {key: self.fact(key) or word for key, word in fallback.items()}
        if body:
            found = {
                key: self.shown(word) if self.fact(key) else word for key, word in found.items()
            }
        return {**found, "locked_for": duration(self._language, _LOCK_MINUTES)}


def _expiry_minutes(context: Mapping[str, object]) -> int | None:
    for key, factor in (("expiry_minutes", 1), ("expiry_hours", 60)):
        value = context.get(key)
        if isinstance(value, int) and value > 0:
            return value * factor
    return None


def _button_url(spec: MessageSpec, context: Mapping[str, object]) -> str | None:
    if spec.path is not None:
        return frontend_url(spec.path)
    if spec.token_link:
        # ``accept_url`` is the name in tasks queued before the account emails.
        return own_link(context.get("action_url")) or own_link(context.get("accept_url"))
    return None


def build_account_message(
    name: str, context: Mapping[str, object], *, language: str | None = None
) -> AccountMessage:
    """The content of the message ``name``; missing values fall back to neutral words."""
    code = language_of(language) or DEFAULT_LANGUAGE
    spec = MESSAGES[name]
    common = texts(code)
    message = common["messages"][name]
    values = _Values(code, context)
    in_body, in_subject = values.words(body=True), values.words(body=False)
    recipient = values.recipient()
    facts = [
        (common["facts"][key], values.shown(value))
        for key in spec.facts
        if (value := values.fact(key)) is not None
    ]
    url = _button_url(spec, context)
    minutes = _expiry_minutes(context) if spec.token_link else None
    return AccountMessage(
        subject=message["subject"].format(**in_subject),
        language=code,
        direction="rtl" if code in RIGHT_TO_LEFT else "ltr",
        title=message["title"].format(**in_body),
        greeting=(
            common["greeting"].format(name=values.shown(recipient))
            if recipient
            else common["greeting_plain"]
        ),
        paragraphs=[line.format(**in_body) for line in message["body"]],
        facts=facts,
        action_label=message["action"] if url else None,
        action_url=url,
        link_help=common["link_help"] if url and spec.token_link else None,
        expiry=common["expiry"].format(duration=duration(code, minutes)) if minutes else None,
        note=common["notes"].get(spec.note),
        reason=common["reasons"][spec.reason],
    )
