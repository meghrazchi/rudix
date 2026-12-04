"""Chat result caches (1.2.0, R12-08).

Every cache lives in the application cache (``app.core.cache``): organization-scoped keys
versioned by the organization cache version, values on ``REDIS_CACHE_URL`` when it is set.
``CACHE_ENABLED=false`` turns all of them off; each also has its own switch:

- rewrite result (``CHAT_REWRITE_CACHE_*``): the query rewriter's output for a normalized
  question, rewrite model, and rewrite prompt version;
- retrieval result (``CHAT_RETRIEVAL_CACHE_*``): the access-filtered retrieved chunks for the
  user's permission fingerprint, scope, retrieval queries, index generation, and retrieval
  settings; a short TTL;
- exact answer (``CHAT_ANSWER_CACHE_*``, D6: on): a final grounded answer for the same
  permission fingerprint, scope, normalized question, answer settings, index generation,
  template, and model. Refusals, not-found answers, low-confidence answers, and answers whose
  verification or citation validation failed are never stored;
- semantic answer (``CHAT_SEMANTIC_ANSWER_CACHE_*``, D6: off): a stored answer of another
  question in the same key space whose embedding similarity is at least the threshold.

The permission fingerprint covers at most ``CHAT_ANSWER_CACHE_MAX_SCOPE_DOCUMENTS``
documents; a larger scope is not cached (retrieval and answer caches are skipped).
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class ChatCacheSettings(BaseModel):
    chat_rewrite_cache_enabled: bool = True
    chat_rewrite_cache_ttl_seconds: int = Field(default=3600, ge=1, le=604_800)
    chat_retrieval_cache_enabled: bool = True
    chat_retrieval_cache_ttl_seconds: int = Field(default=120, ge=1, le=86_400)
    chat_answer_cache_enabled: bool = True
    chat_answer_cache_ttl_seconds: int = Field(default=3600, ge=1, le=604_800)
    chat_answer_cache_max_scope_documents: int = Field(default=2000, ge=1, le=100_000)
    chat_semantic_answer_cache_enabled: bool = False
    chat_semantic_answer_cache_threshold: float = Field(default=0.97, ge=0.8, le=1.0)
    chat_semantic_answer_cache_max_entries: int = Field(default=50, ge=1, le=500)
