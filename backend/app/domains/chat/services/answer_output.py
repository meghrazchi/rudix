"""Parsed answer output and its post-processing (R12-05).

``ParsedCitation`` and ``ParsedLLMOutput`` are re-exported by ``llm_service`` (their
historical home).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from app.core.token_profile import token_int

if TYPE_CHECKING:
    from app.domains.ai.profile.schemas import ResolvedTaskProfile


class ParsedCitation(BaseModel):
    # R12-05: the lean prompt asks for the short reference only (``chunk_id``); document,
    # file, and page are joined back from it, so ``document_id`` may be absent.
    document_id: str = ""
    chunk_id: str
    filename: str | None = None
    page_number: int | None = None
    text_snippet: str | None = None


class ParsedLLMOutput(BaseModel):
    answer: str
    not_found: bool
    citations: list[ParsedCitation] = Field(default_factory=list)


def resolve_citation_refs(
    citations: list[ParsedCitation], refs: Mapping[str, ParsedCitation]
) -> list[ParsedCitation]:
    """Join the full citation back onto each short reference (R12-05, lean prompt).

    A known reference (``c3``, also written ``[c3]`` or ``C3``) becomes the retrieved chunk's
    citation; an unknown one keeps what the model wrote, so citation validation counts it
    invalid. The model's snippet is dropped either way: the server fills snippets from the
    cited chunk."""
    resolved: list[ParsedCitation] = []
    for citation in citations:
        target = refs.get(citation.chunk_id.strip().strip("[]").strip().lower())
        resolved.append(
            target.model_copy()
            if target is not None
            else citation.model_copy(update={"text_snippet": None})
        )
    return resolved


def answer_max_tokens(resolved_profile: ResolvedTaskProfile | None) -> int | None:
    """``max_tokens`` of an answer call (R12-05).

    Opt-in: ``None`` (the provider default, the behaviour before 1.2.0) while
    ``CHAT_ANSWER_MAX_OUTPUT_TOKENS`` is ``0``, even when the chat model profile stores a
    ``max_tokens`` (stored but never sent before). Once the setting is above ``0``, the
    profile's own value wins, else the setting applies."""
    cap = token_int("chat_answer_max_output_tokens")
    if not cap:
        return None
    if resolved_profile is not None and resolved_profile.max_tokens:
        return resolved_profile.max_tokens
    return cap
