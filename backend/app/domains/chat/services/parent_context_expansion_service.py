"""Parent-context expansion service — F300.

When a child chunk (chunk_level=1) is retrieved, substitute its text with the
parent section text inside the LLM prompt so the model receives richer surrounding
context.  Citations stay linked to the precise child chunk; expansion is purely
a prompt-construction step.

Permission safety: parent text is sourced from the same document as its child
chunk.  All documents are already org-scoped before reaching this service, so no
additional permission check is required.

Token-budget enforcement: each parent text is truncated (at a word boundary) to
``max_tokens_per_chunk`` tokens before insertion into the context map, counted by
``CHAT_CONTEXT_TOKEN_COUNTER`` (R12-05: an estimate by default, or the tokenizer).
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domains.chat.services.token_count import count_tokens, truncate_to_tokens

_estimate_tokens = count_tokens
_truncate_to_budget = truncate_to_tokens


@dataclass(frozen=True)
class ParentExpansionResult:
    """Diagnostic data from a single expansion pass."""

    context_map: dict[str, str]
    """Mapping of str(chunk_id) → expanded text to use in the LLM prompt."""
    expanded_count: int
    """Number of child chunks whose context was replaced with parent text."""
    child_hit_count: int
    """Total child chunks (chunk_level=1) present in the input set."""
    tokens_used: int
    """Estimated token count of all inserted parent texts (post-truncation)."""
    repeated_parent_count: int = 0
    """Child chunks that kept their own text because an earlier one brought the parent."""


class ParentContextExpansionService:
    """Expands retrieved child chunks to their parent section text for the LLM prompt."""

    def expand(
        self,
        *,
        chunks: list,
        enabled: bool = True,
        max_tokens_per_chunk: int = 512,
        dedupe: bool = False,
    ) -> ParentExpansionResult:
        """Build a context map substituting parent text for qualifying child chunks.

        Args:
            chunks: List of ``RetrievedChunk`` objects (must have ``chunk_level``,
                ``parent_text``, and ``chunk_id`` attributes).
            enabled: When ``False``, returns an empty result with no expansion.
            max_tokens_per_chunk: Hard cap on parent-text tokens per chunk. Parent
                texts that exceed this limit are truncated at a word boundary.
            dedupe: Insert each parent text once (``CHAT_PARENT_CONTEXT_DEDUPE_ENABLED``). The
                next children of the same parent keep their own, shorter text, so every
                chunk stays citable and its passage is still in the prompt.

        Returns:
            A :class:`ParentExpansionResult` with the context map and diagnostics.
            The caller should pass ``result.context_map`` to the prompt builder so
            that child chunk text is replaced with parent text in the LLM context.
        """
        child_hit_count = sum(
            1
            for c in chunks
            if getattr(c, "chunk_level", 0) == 1 and getattr(c, "parent_text", None)
        )

        if not enabled or child_hit_count == 0:
            return ParentExpansionResult(
                context_map={},
                expanded_count=0,
                child_hit_count=child_hit_count,
                tokens_used=0,
            )

        context_map: dict[str, str] = {}
        total_tokens = 0
        inserted: set[str] = set()
        repeated = 0

        for chunk in chunks:
            parent_text = getattr(chunk, "parent_text", None)
            if getattr(chunk, "chunk_level", 0) != 1 or not parent_text:
                continue

            expanded = _truncate_to_budget(parent_text.strip(), max_tokens_per_chunk)
            if not expanded:
                continue
            if dedupe and expanded in inserted:
                repeated += 1
                continue
            inserted.add(expanded)

            context_map[str(chunk.chunk_id)] = expanded
            total_tokens += _estimate_tokens(expanded)

        return ParentExpansionResult(
            context_map=context_map,
            expanded_count=len(context_map),
            child_hit_count=child_hit_count,
            tokens_used=total_tokens,
            repeated_parent_count=repeated,
        )
