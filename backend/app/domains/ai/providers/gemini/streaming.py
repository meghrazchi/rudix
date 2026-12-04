"""Gemini stream chunks as ``ChatCompletionChunk`` items (R11-06).

Every streamed ``GenerateContentResponse`` carries a text increment and, usually, the usage
so far (the last one carries the final counts, so later chunks replace earlier ones).
Cached prompt tokens are reported on the final chunk only, since they are summed per chunk.
The chunk with a ``finish_reason`` ends the answer. A blocked prompt or a safety finish raises
the content-filter error. Thought parts are skipped.
"""

from __future__ import annotations

from typing import Any

from app.domains.ai.providers.gemini.wire import (
    candidate_parts,
    finish_reason,
    normalize_stop_reason,
    part_text,
    raise_on_block,
    usage_counts,
)
from app.domains.ai.providers.protocols import ChatCompletionChunk


def parse_stream_chunk(response: Any) -> ChatCompletionChunk | None:
    """One streamed response as a chunk; ``None`` when it carries nothing to report."""
    raise_on_block(response)
    text = "".join(
        value for value in (part_text(part) for part in candidate_parts(response)) if value
    )
    usage = getattr(response, "usage_metadata", None)
    reason = normalize_stop_reason(finish_reason(response))
    if not text and usage is None and reason is None:
        return None
    counts = usage_counts(usage)
    model = getattr(response, "model_version", None)
    return ChatCompletionChunk(
        text_delta=text,
        prompt_tokens=counts.prompt_tokens,
        completion_tokens=counts.completion_tokens,
        # Usage is cumulative and repeated on most chunks; the metric layer adds every
        # chunk's cached count, so only the final (finish_reason) chunk reports it.
        cached_prompt_tokens=(
            counts.cached_tokens if usage is not None and reason is not None else None
        ),
        model=str(model) if model else None,
        finish_reason=reason,
    )
