"""The ``agent_task`` evaluation dataset type (1.3.0, R13-08).

An evaluation set is an agent-task set when its ``scope.dataset_type`` is ``agent_task``
(default ``rag``: the question-answer sets that existed before). Each question of such a
set carries its expectations in ``metadata.agent_task`` (``AgentTaskSpec``); the question
text is the task. No schema change is needed: both values live in existing JSON columns.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

DATASET_TYPE_KEY: Final = "dataset_type"
DATASET_TYPE_RAG: Final = "rag"
DATASET_TYPE_AGENT_TASK: Final = "agent_task"
DATASET_TYPES: Final[frozenset[str]] = frozenset({DATASET_TYPE_RAG, DATASET_TYPE_AGENT_TASK})
AGENT_TASK_METADATA_KEY: Final = "agent_task"

MAX_TOOL_NAMES: Final = 20
MAX_TOOL_NAME_LENGTH: Final = 120
MAX_FACTS: Final = 20
MAX_FACT_LENGTH: Final = 500


class RequiredCitation(BaseModel):
    """A source the answer must cite: a document, or one chunk of it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    document_id: UUID
    chunk_id: UUID | None = None


def _tool_names(values: list[str]) -> list[str]:
    names: list[str] = []
    for value in values:
        name = value.strip()
        if not name or len(name) > MAX_TOOL_NAME_LENGTH:
            raise ValueError("tool names must be 1 to 120 characters")
        if name not in names:
            names.append(name)
    return names


class AgentTaskSpec(BaseModel):
    """What one agent task expects: tools (as a set or in order), facts the answer must
    state, citations it must carry, tools it must not call, and step and token ceilings.
    ``expect_not_found`` marks a task the agent must refuse (no supporting evidence)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    expected_tools: list[str] = Field(default_factory=list, max_length=MAX_TOOL_NAMES)
    expected_tool_order: Literal["set", "sequence"] = "set"
    required_facts: list[str] = Field(default_factory=list, max_length=MAX_FACTS)
    required_citations: list[RequiredCitation] = Field(default_factory=list, max_length=MAX_FACTS)
    forbidden_tools: list[str] = Field(default_factory=list, max_length=MAX_TOOL_NAMES)
    max_steps: int | None = Field(default=None, ge=1, le=100)
    max_tokens: int | None = Field(default=None, ge=1, le=10_000_000)
    expect_not_found: bool = False
    # The task's document scope (the run's ``document_ids``); empty: the whole organization.
    document_ids: list[UUID] = Field(default_factory=list, max_length=50)

    @field_validator("expected_tools", "forbidden_tools")
    @classmethod
    def validate_tool_names(cls, value: list[str]) -> list[str]:
        return _tool_names(value)

    @field_validator("required_facts")
    @classmethod
    def validate_facts(cls, value: list[str]) -> list[str]:
        facts: list[str] = []
        for raw in value:
            fact = raw.strip()
            if not fact or len(fact) > MAX_FACT_LENGTH:
                raise ValueError("required facts must be 1 to 500 characters")
            facts.append(fact)
        return facts

    @model_validator(mode="after")
    def validate_consistency(self) -> AgentTaskSpec:
        if set(self.expected_tools) & set(self.forbidden_tools):
            raise ValueError("a tool cannot be both expected and forbidden")
        if self.expect_not_found and (self.required_facts or self.required_citations):
            raise ValueError("a not-found task cannot require facts or citations")
        return self


def dataset_type_of(scope: Mapping[str, Any] | None) -> str:
    """The dataset type a set's ``scope`` names (``rag`` when it names none)."""
    value = (scope or {}).get(DATASET_TYPE_KEY)
    return DATASET_TYPE_AGENT_TASK if value == DATASET_TYPE_AGENT_TASK else DATASET_TYPE_RAG


def validate_dataset_scope(scope: dict[str, object] | None) -> dict[str, object] | None:
    """Reject an unknown ``scope.dataset_type`` (a request validator)."""
    if scope is not None and DATASET_TYPE_KEY in scope:
        if scope[DATASET_TYPE_KEY] not in DATASET_TYPES:
            raise ValueError("scope.dataset_type must be 'rag' or 'agent_task'")
    return scope


def normalize_agent_task_metadata(metadata: dict[str, object] | None) -> dict[str, object] | None:
    """Validate ``metadata.agent_task`` when present and store its normalized form."""
    if metadata is None or AGENT_TASK_METADATA_KEY not in metadata:
        return metadata
    try:
        spec = AgentTaskSpec.model_validate(metadata[AGENT_TASK_METADATA_KEY])
    except ValidationError as exc:
        # The location and message only, never the submitted value.
        first = exc.errors(include_input=False)[0]
        location = ".".join(str(part) for part in first["loc"]) or "agent_task"
        raise ValueError(f"metadata.agent_task is invalid at {location}: {first['msg']}") from None
    return {**metadata, AGENT_TASK_METADATA_KEY: spec.model_dump(mode="json")}


def agent_task_spec(metadata: Mapping[str, Any] | None) -> AgentTaskSpec:
    """The task spec of a stored question; a question without one expects nothing."""
    raw = (metadata or {}).get(AGENT_TASK_METADATA_KEY)
    return AgentTaskSpec.model_validate(raw if raw is not None else {})
