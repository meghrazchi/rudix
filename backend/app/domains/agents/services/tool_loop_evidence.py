"""The chunks a ``tool_loop`` run retrieved (R13-04).

The final answer of a run is generated only from chunks the run's own tools returned:

- the citations of the grounded tools (``answer_from_context``, ``summarize_document``,
  ``compare_documents``), with their retrieval scores;
- the passages ``read_chunks`` returned (no retrieval score).

Only chunk IDs and scores are kept, never text: the final answer reloads the text by ID
under the run's organization and the principal's ``cite`` permission. A resumed run
rebuilds the evidence from its completed steps' outputs, whose IDs survive redaction.

R13-05: evidence is recorded from the result the model saw (``tool_result_guard``): a
citation or passage whose text was withheld as a possible prompt injection is not
evidence, and a grounded answer whose own text was withheld is never kept as a draft.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.domains.agents.schemas import AgentRuntimeMode
from app.domains.agents.services.tool_result_guard import is_withheld

# Tools whose output is a grounded answer, the mode it answers, and the answer key.
GROUNDED_TOOLS: dict[str, tuple[AgentRuntimeMode, str]] = {
    "answer_from_context": (AgentRuntimeMode.answer, "response"),
    "summarize_document": (AgentRuntimeMode.summarize, "summary"),
    "compare_documents": (AgentRuntimeMode.compare, "comparison"),
}
READ_CHUNKS_TOOL = "read_chunks"


def answer_key(mode: AgentRuntimeMode) -> str:
    keys = {grounded_mode: key for grounded_mode, key in GROUNDED_TOOLS.values()}
    return keys.get(mode, "response")


def _chunk_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(UUID(value))
    except ValueError:
        return None


def _score(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


@dataclass
class EvidenceChunk:
    chunk_id: str
    similarity_score: float = 0.0
    rerank_score: float | None = None


@dataclass
class GroundedDraft:
    """A grounded tool's answer: the tool, its output, and the chunk IDs it cited."""

    tool_name: str
    output: dict[str, Any]
    chunk_ids: list[str]


@dataclass
class RunEvidence:
    chunks: dict[str, EvidenceChunk] = field(default_factory=dict)
    # Grounded tool outputs that answered with at least one citation, in run order.
    answered: list[GroundedDraft] = field(default_factory=list)
    read_passages: int = 0

    def record(self, tool_name: str, output: dict[str, Any]) -> None:
        if tool_name in GROUNDED_TOOLS:
            self._record_grounded(tool_name, output)
        elif tool_name == READ_CHUNKS_TOOL:
            items = output.get("items")
            for item in items if isinstance(items, list) else []:
                if is_withheld(item):
                    continue
                chunk_id = _chunk_id(item.get("chunk_id")) if isinstance(item, dict) else None
                if chunk_id is not None:
                    self._add(EvidenceChunk(chunk_id=chunk_id))
                    self.read_passages += 1

    def _record_grounded(self, tool_name: str, output: dict[str, Any]) -> None:
        citations = output.get("citations")
        cited: list[str] = []
        for citation in citations if isinstance(citations, list) else []:
            if not isinstance(citation, dict) or is_withheld(citation):
                continue
            chunk_id = _chunk_id(citation.get("chunk_id"))
            if chunk_id is None:
                continue
            cited.append(chunk_id)
            self._add(
                EvidenceChunk(
                    chunk_id=chunk_id,
                    similarity_score=_score(citation.get("similarity_score")) or 0.0,
                    rerank_score=_score(citation.get("rerank_score")),
                )
            )
        debug = output.get("debug")
        fallback = isinstance(debug, dict) and debug.get("citation_fallback_used") is True
        # An answer whose model citations were all invalid is never kept as a draft.
        usable = output.get("not_found") is not True and not fallback and not is_withheld(output)
        if cited and usable:
            self.answered.append(GroundedDraft(tool_name, output, cited))

    def _add(self, chunk: EvidenceChunk) -> None:
        known = self.chunks.get(chunk.chunk_id)
        if known is None:
            self.chunks[chunk.chunk_id] = chunk
            return
        # A chunk seen twice keeps its best retrieval scores.
        known.similarity_score = max(known.similarity_score, chunk.similarity_score)
        if chunk.rerank_score is not None:
            known.rerank_score = max(known.rerank_score or 0.0, chunk.rerank_score)

    def draft(self, *, budget_reached: bool) -> GroundedDraft | None:
        """The grounded tool answer to verify instead of generating a new one: one grounded
        answer and no other evidence (every evidence chunk is one it cites), or a budget
        stopped the run (no new generation then; the last grounded answer is verified)."""
        if not self.answered:
            return None
        if budget_reached:
            return self.answered[-1]
        if len(self.answered) == 1 and set(self.chunks) == set(self.answered[0].chunk_ids):
            return self.answered[0]
        return None

    def needs_generation(self, *, budget_reached: bool) -> bool:
        """Whether the final answer is a new generation over the evidence."""
        return bool(self.chunks) and not budget_reached and self.draft(budget_reached=False) is None
