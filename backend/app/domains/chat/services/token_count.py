"""Token counts where the chat context budget is enforced (R12-05).

``CHAT_CONTEXT_TOKEN_COUNTER=estimate`` (the default) keeps the legacy approximation of four
characters per token. ``tokenizer`` counts with the ``cl100k_base`` BPE (``tiktoken``, already
used by chunking); counts are cached per text, and the encoding is loaded once. When the
encoding cannot be loaded (an offline host without the cached BPE file) the estimate is used,
so the budget is always enforced.
"""

from __future__ import annotations

from functools import lru_cache

import tiktoken
from tiktoken import Encoding

from app.core.config import settings
from app.domains.documents.chunking.strategies._base import encode_text

CHARS_PER_TOKEN = 4
_ENCODING_NAME = "cl100k_base"
# Chunk texts are a few KiB each; 1024 entries bound the cache to a few MiB.
_COUNT_CACHE_SIZE = 1024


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


@lru_cache(maxsize=_COUNT_CACHE_SIZE)
def _tokenizer_count(text: str) -> int:
    encoding = _encoding()
    assert encoding is not None  # only called once the encoding loaded
    return len(encode_text(encoding, text))


def count_tokens(text: str) -> int:
    """Tokens in ``text`` (at least 1), by the configured counter."""
    if _active_encoding() is None:
        return max(1, len(text) // CHARS_PER_TOKEN)
    return max(1, _tokenizer_count(text))


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """``text`` cut to ``max_tokens`` at a word boundary (unchanged when it fits)."""
    encoding = _active_encoding()
    if encoding is None:
        char_budget = max_tokens * CHARS_PER_TOKEN
        if len(text) <= char_budget:
            return text
        head = text[:char_budget]
    else:
        token_ids = encode_text(encoding, text)
        if len(token_ids) <= max_tokens:
            return text
        head = encoding.decode(token_ids[:max_tokens])
    truncated = head.rsplit(" ", 1)[0]
    return truncated if truncated else head
