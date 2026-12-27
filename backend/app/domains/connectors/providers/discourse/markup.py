"""Takes HTML apart in one pass.

The parser of the standard library takes minutes for a text full of open tags and gives up at
a very long character number, so one text could hold up or end every run.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from html import unescape

# Quoted values may hold ">". Possessive, so nothing is ever tried twice.
_TAG = re.compile(
    r"<(/?)([a-zA-Z][a-zA-Z0-9]{0,30})\b"
    r"((?:[^<>\"']|\"[^\"<]*\"|'[^'<]*')*+|[^<>]*)>"
)
_SKIPPED_END = {
    name: re.compile(rf"</{name}\b[^<>]*>", re.IGNORECASE) for name in ("script", "style")
}
# Longer than any character number; Python refuses to read thousands of digits.
_LONG_NUMBER = re.compile(r"&#[0-9]{8,}")


def plain(text: str) -> str:
    """Text with its character references resolved."""
    return unescape(_LONG_NUMBER.sub("&#0", text))


def pieces(html: str) -> Iterator[tuple[str, str, str]]:
    """``("text", text, "")``, ``("open", tag, attributes)`` or ``("close", tag, "")``."""
    at = 0
    while (start := html.find("<", at)) >= 0:
        if start > at:
            yield "text", plain(html[at:start]), ""
        tag = _TAG.match(html, start)
        if tag is None:
            # A comment or a declaration, or a "<" that is only a sign.
            closing = "-->" if html.startswith("<!--", start) else ">"
            if html.startswith(("<!", "<?"), start):
                end = html.find(closing, start)
                if end < 0:
                    return
                at = end + len(closing)
            else:
                yield "text", "<", ""
                at = start + 1
            continue
        at = tag.end()
        name = tag[2].lower()
        if name in _SKIPPED_END:
            end_tag = None if tag[1] else _SKIPPED_END[name].search(html, at)
            if end_tag is not None:
                at = end_tag.end()
            elif not tag[1]:
                return
            continue
        yield "close" if tag[1] else "open", name, tag[3]
    if at < len(html):
        yield "text", plain(html[at:]), ""
