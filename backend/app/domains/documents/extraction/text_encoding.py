"""The encoding of a TXT file, for files that are not UTF-8.

Windows programs still write UTF-16 and the code pages 1252 (Western European) and 1256
(Arabic, Persian). Read as UTF-8, every umlaut or the whole Arabic text would be lost. Only
these are recognized; anything else is read as UTF-8 with replacement characters, as before.
"""

from __future__ import annotations

import codecs
from string import ascii_letters

SAMPLE_BYTES = 1024 * 1024
DEFAULT = "utf-8"
_MARKS = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
_REPLACED = "\ufffd"
_ASCII = bytes(range(0x80))
_LETTERS = ascii_letters.encode() + bytes(range(0x80, 0x100))
# Bytes of the most frequent Arabic and Persian letters in code page 1256 (alef, lam, waw,
# yeh, noon, reh, teh, meem, dal, heh). In other code pages they are rare or mixed letters.
_FREQUENT_ARABIC = b"\xc7\xe1\xe6\xed\xe4\xd1\xca\xe3\xcf\xe5"
# Bytes of code page 1252 that are letters or marks of English, German, Spanish, and French.
_WESTERN = (
    "äöüÄÖÜßàâçéèêëîïôûùÿœæÀÂÇÉÈÊËÎÏÔÛÙŒáíóúñÁÍÓÚÑ¿¡«»„“”‚‘’–—…€§°·•©®™²³¹½¼¾ªº´×\xa0£µ±".encode(
        "cp1252"
    )
)


def detect_encoding(sample: bytes) -> str:
    """``sample`` is the start of the file and may end inside a character."""
    for mark, name in _MARKS:
        if sample.startswith(mark):
            return name
    wide = _wide_encoding(sample)
    if wide is not None:
        return wide
    high = sample.translate(None, _ASCII)
    if not high:
        return DEFAULT
    text = codecs.getincrementaldecoder("utf-8")(errors="replace").decode(sample)
    damaged = text.count(_REPLACED)
    readable = len(text) - len(text.encode("ascii", "ignore")) - damaged
    if readable >= damaged:
        return DEFAULT  # UTF-8 with at most a few damaged places
    if len(high) > 0.5 * _count(sample, _LETTERS):
        return "cp1256" if _count(high, _FREQUENT_ARABIC) > 0.5 * len(high) else DEFAULT
    return "cp1252" if _count(high, _WESTERN) >= 0.95 * len(high) else DEFAULT


def _count(data: bytes, wanted: bytes) -> int:
    return len(data) - len(data.translate(None, wanted))


def _wide_encoding(sample: bytes) -> str | None:
    """UTF-16 without a mark: spaces and line ends have a zero byte on one side only."""
    pairs = len(sample) // 2
    if not pairs:
        return None
    even, odd = sample[0 : 2 * pairs : 2], sample[1 : 2 * pairs : 2]
    for name, high, low in (("utf-16-le", odd, even), ("utf-16-be", even, odd)):
        if high.count(0) > 0.1 * pairs and low.count(0) < 0.01 * pairs:
            return name
    return None
