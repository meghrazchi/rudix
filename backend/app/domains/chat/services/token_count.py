"""Token counts where the chat context budget is enforced (R12-05).

``CHAT_CONTEXT_TOKEN_COUNTER=estimate`` (the default) keeps the legacy approximation of four
characters per token. ``tokenizer`` counts with the ``cl100k_base`` BPE (``tiktoken``, already
used by chunking); counts are cached by a SHA-256 digest of the text (the cache never holds
document text), and the encoding is loaded once. When the encoding cannot be loaded (an
offline host without the cached BPE file) the estimate is used, so the budget is always
enforced.
"""

from __future__ import annotations

from collections import OrderedDict
from functools import lru_cache
from hashlib import sha256

import tiktoken
from tiktoken import Encoding

from app.core.config import settings

CHARS_PER_TOKEN = 4
_ENCODING_NAME = "cl100k_base"
# Entries are a 32-byte digest and an int, so 1024 of them stay well under 1 MiB.
_COUNT_CACHE_SIZE = 1024
_count_cache: OrderedDict[bytes, int] = OrderedDict()


@lru_cache(maxsize=1)
def _encoding() -> Encoding | None:
    try:
        return tiktoken.get_encoding(_ENCODING_NAME)
    except Exception:  # any load failure falls back to the estimate
        return None


def _active_encoding() -> Encoding | None:
    if settings.chat_context_token_counter != "tokenizer":
        return None
    return _encoding()


def _encode(encoding: Encoding, text: str) -> list[int]:
    return encoding.encode(text, disallowed_special=())


def _tokenizer_count(encoding: Encoding, text: str) -> int:
    """Token count of ``text``, from a least-recently-used cache keyed by its digest."""
    key = sha256(text.encode("utf-8")).digest()
    cached = _count_cache.get(key)
    if cached is not None:
        _count_cache.move_to_end(key)
        return cached
    count = len(_encode(encoding, text))
    _count_cache[key] = count
    if len(_count_cache) > _COUNT_CACHE_SIZE:
        _count_cache.popitem(last=False)
    return count


def clear_count_cache() -> None:
    """Empty the token-count cache (tests)."""
    _count_cache.clear()


def count_tokens(text: str) -> int:
    """Tokens in ``text`` (at least 1), by the configured counter."""
    encoding = _active_encoding()
    if encoding is None:
        return max(1, len(text) // CHARS_PER_TOKEN)
    return max(1, _tokenizer_count(encoding, text))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """``text`` cut to ``max_tokens`` at a word boundary (unchanged when it fits)."""
    encoding = _active_encoding()
    if encoding is None:
        char_budget = max_tokens * CHARS_PER_TOKEN
        if len(text) <= char_budget:
            return text
        head = text[:char_budget]
    else:
        token_ids = _encode(encoding, text)
        if len(token_ids) <= max_tokens:
            return text
        # A cut inside a multi-byte character leaves an incomplete UTF-8 tail: drop it
        # rather than send U+FFFD (CJK text has no spaces for the word-boundary cut).
        head = encoding.decode_bytes(token_ids[:max_tokens]).decode("utf-8", errors="ignore")
    truncated = head.rsplit(" ", 1)[0]
    return truncated if truncated else head
