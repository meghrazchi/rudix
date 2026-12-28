"""Make values that people chose safe for a message: names, subjects, links, provider errors.

A name in an email is written by someone else than its reader, and mail programs turn text that
looks like an address into a link. So names lose control and direction characters, are cut, and
a name that is really a link or an address is not shown at all.
"""

from __future__ import annotations

import re

from app.core.config import settings

NAME_LIMIT = 80
SUBJECT_LIMIT = 200

_CONTROL = re.compile("[\u0000-\u001f\u007f-\u009f\u2028\u2029]+")
# Zero-width and direction characters. U+200C and U+200D stay: Persian and emoji need them.
_INVISIBLE = re.compile("[\u00ad\u200b\u200e\u200f\u202a-\u202e\u2060-\u2069\ufeff]+")
_LINK = re.compile(r"://|\bwww\.|@|\w\.\w[\w.-]*/", re.IGNORECASE)
_DOT_IN_WORD = re.compile(r"\.(?=\w)")
_ONE_ADDRESS = re.compile(r"[^@\s,;:<>\"()]+@[^@\s,;:<>\"()]+")
WORD_JOINER = "\u2060"


def one_line(value: object) -> str:
    """The text on one line, without control and direction characters."""
    text = _INVISIBLE.sub("", _CONTROL.sub(" ", str(value)))
    return " ".join(text.split())


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def safe_name(value: object | None, *, limit: int = NAME_LIMIT) -> str | None:
    """A name to print, or None when there is none or it carries a link or an address."""
    if value is None:
        return None
    text = one_line(value)
    if not text or _LINK.search(text):
        return None
    return _cut(text, limit)


def without_links(text: str) -> str:
    """``Example.com`` looks the same, but mail programs do not make a link of it."""
    return _DOT_IN_WORD.sub("." + WORD_JOINER, text)


def header_text(value: str) -> str:
    """A header value (subject, sender name): one line, so it cannot start a new header."""
    return _cut(one_line(value), SUBJECT_LIMIT)


def frontend_url(path: str = "") -> str:
    return str(settings.frontend_base_url).rstrip("/") + path


def own_link(value: object | None) -> str | None:
    """The link when it leads to the configured frontend, else None."""
    base = frontend_url()
    if not isinstance(value, str) or one_line(value) != value:
        return None
    return value if value == base or value.startswith(base + "/") else None


def is_single_address(value: str) -> bool:
    """One address and nothing else: no second recipient, no name, no line break."""
    return _ONE_ADDRESS.fullmatch(value) is not None


def provider_error(detail: str, *, recipient: str) -> str:
    """A provider's error text without the recipient's address."""
    hidden = re.sub(re.escape(recipient), "[recipient]", detail, flags=re.IGNORECASE)
    return hidden[:512]
