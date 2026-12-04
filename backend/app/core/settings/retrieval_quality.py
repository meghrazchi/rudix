"""Retrieval quality defaults (1.2.0, R12-10).

Both switches default to the earlier behaviour; the defaults only change in R12-12 for a
package whose evaluation gate passed.

- ``CHAT_QUERY_FILTERS_ENABLED``: deterministic query-time filters (file type and a document
  year range named in the question) narrow the authorised document ids before the Qdrant and
  keyword searches. A filter that would leave no document is not applied.
- ``CHAT_NEAR_DUPLICATE_COLLAPSE_ENABLED``: retrieved chunks with the same ``chunk_hash``
  (repeated passages across documents or versions) are collapsed to the best-scored one
  before rerank and context packing.
"""

from __future__ import annotations

from pydantic import BaseModel


class RetrievalQualitySettings(BaseModel):
    chat_query_filters_enabled: bool = False
    chat_near_duplicate_collapse_enabled: bool = False
