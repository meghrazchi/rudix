"""HTML and character references from a source, read without trusting them.

Python refuses to read a number of thousands of digits, and ``&#...;`` may hold one. An error
while a list is read would end the sync of the whole source because of one text.
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

# No character has a number this long; leading zeros do not matter to anybody either.
_LONG_NUMBER = re.compile(r"&#[0-9]{20,};?")
_UNKNOWN = "\N{REPLACEMENT CHARACTER}"


def unescape(text: str) -> str:
    """``html.unescape`` for any text."""
    return html.unescape(_LONG_NUMBER.sub(_UNKNOWN, text))


class SafeHTMLParser(HTMLParser):
    """``HTMLParser`` for any text."""

    def feed(self, data: str) -> None:
        super().feed(_LONG_NUMBER.sub(_UNKNOWN, data))
