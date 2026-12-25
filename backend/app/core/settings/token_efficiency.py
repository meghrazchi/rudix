"""Token efficiency settings: one profile over the token switches, and new switches.

``TOKEN_PROFILE`` (``standard``, ``balanced``, ``economy``) picks a coherent set of values for
the settings listed in ``app.core.token_profile``. ``standard`` (the default) changes nothing.
An organization may choose its own profile (``token_profile`` of its model provider settings).
A listed setting the deployment sets explicitly always wins over the profile.

Switches that may change an answer, or an extracted graph, default to off:

- ``RERANK_COMPACT_PROMPT_ENABLED``: the listwise reranker labels candidates ``c1``, ``c2``
  instead of by chunk UUID and asks for an output budget its answer fits in;
- ``CHAT_PARENT_CONTEXT_DEDUPE_ENABLED``: a parent section already in the prompt is not
  repeated for its next child chunk, which keeps its own text;
- ``AGENT_LEAN_TOOL_RESULTS_ENABLED``: diagnostics and empty fields are left out of the tool
  results the agent model reads (stored steps keep them);
- ``RERANK_SKIP_IMPOSSIBLE_OUTPUT_ENABLED``: a listwise rerank whose answer cannot fit in its
  output cap is not sent, and the vector order is used. A server that enforces the cap gives
  the same order after a paid call; one that ignores it returns usable scores, which are lost;
- ``GRAPH_EXTRACTION_COMBINED_ENABLED``: entities and relations in one call per batch;
- ``GRAPH_EXTRACTION_SKIP_UNLINKABLE_CHUNKS``: the relation pass leaves out chunks with fewer
  than two known entities.

These do not change an answer and default to on:

- ``AGENT_HISTORY_CACHE_HINT_ENABLED``: a prompt-cache breakpoint on the newest message of an
  agent run (providers with explicit caching);
- ``CHAT_ANSWER_SINGLE_FLIGHT_ENABLED``: an identical question asked while the same process
  is answering it waits for that answer, at most ``CHAT_ANSWER_SINGLE_FLIGHT_WAIT_SECONDS``
  and at most a quarter of what is left of the run's deadline.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

TokenProfileName = Literal["standard", "balanced", "economy"]


class TokenEfficiencySettings(BaseModel):
    token_profile: TokenProfileName = "standard"
    rerank_compact_prompt_enabled: bool = False
    rerank_skip_impossible_output_enabled: bool = False
    chat_parent_context_dedupe_enabled: bool = False
    chat_answer_single_flight_enabled: bool = True
    chat_answer_single_flight_wait_seconds: float = Field(default=5.0, ge=0.1, le=120.0)
    agent_lean_tool_results_enabled: bool = False
    agent_history_cache_hint_enabled: bool = True
    graph_extraction_combined_enabled: bool = False
    graph_extraction_skip_unlinkable_chunks: bool = False
