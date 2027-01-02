from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.schemas import (
    ToolBudget,
    ToolCall,
    ToolEffectPolicy,
    ToolRedactionPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services.tool_model_texts import (
    MODEL_DESCRIPTIONS,
    RESULT_SUMMARY_SCHEMAS,
)
from app.domains.agents.services.workflow_tool_specs import workflow_tool_specs
from app.models.enums import OrganizationRole

ToolHandler = Callable[
    [ToolCall, AuthenticatedPrincipal],
    Awaitable[dict[str, Any] | None] | dict[str, Any] | None,
]


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    handler: ToolHandler


class ToolRegistry:
    """Typed allowlist registry for internal agent tool execution."""

    def __init__(self, *, specs: tuple[ToolSpec, ...] | None = None) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, ToolHandler] = {}
        if specs:
            for spec in specs:
                self.register_spec(spec)

    def register_spec(self, spec: ToolSpec) -> None:
        if spec.name in self._specs:
            raise ValueError(f"Duplicate tool spec registration: {spec.name}")
        self._specs[spec.name] = spec

    def register_handler(self, *, tool_name: str, handler: ToolHandler) -> None:
        if tool_name not in self._specs:
            raise ValueError(f"Tool handler registered for unknown spec: {tool_name}")
        if tool_name in self._handlers:
            raise ValueError(f"Duplicate tool handler registration: {tool_name}")
        self._handlers[tool_name] = handler

    def register_tool(self, *, spec: ToolSpec, handler: ToolHandler) -> None:
        self.register_spec(spec)
        self.register_handler(tool_name=spec.name, handler=handler)

    def get_spec(self, tool_name: str) -> ToolSpec | None:
        return self._specs.get(tool_name)

    def get_handler(self, tool_name: str) -> ToolHandler | None:
        return self._handlers.get(tool_name)

    def resolve(self, tool_name: str) -> RegisteredTool | None:
        spec = self.get_spec(tool_name)
        handler = self.get_handler(tool_name)
        if spec is None or handler is None:
            return None
        return RegisteredTool(spec=spec, handler=handler)

    def is_allowed(self, tool_name: str) -> bool:
        return tool_name in self._specs

    def list_specs(self) -> tuple[ToolSpec, ...]:
        return tuple(self._specs.values())

    def list_tool_names(self) -> tuple[str, ...]:
        return tuple(self._specs.keys())


# Tools whose handler waits for a chat model: they get AGENT_MODEL_TOOL_TIMEOUT_MS.
MODEL_TOOL_NAMES = frozenset(
    {
        "answer_from_context",
        "summarize_document",
        "compare_documents",
        "chat.answer",
        "workflow_draft_sections",
        "workflow_check_sources",
    }
)


def tool_timeout_ceiling_ms(tool_name: str) -> int:
    """The deployment's time limit of a tool; an organization override can only lower it."""
    if tool_name in MODEL_TOOL_NAMES:
        return max(settings.agent_tool_timeout_ms, settings.agent_model_tool_timeout_ms)
    return settings.agent_tool_timeout_ms


def build_default_tool_specs(
    *,
    max_calls_per_run: int = 30,
    max_input_bytes: int = 32_768,
    max_output_bytes: int = 65_536,
    timeout_ms: int = 8_000,
) -> tuple[ToolSpec, ...]:
    read_budget = ToolBudget(
        max_calls_per_run=max_calls_per_run,
        max_input_bytes=max_input_bytes,
        max_output_bytes=max_output_bytes,
        timeout_ms=timeout_ms,
        max_retry_attempts=1,
    )
    write_budget = ToolBudget(
        max_calls_per_run=max_calls_per_run,
        max_input_bytes=max_input_bytes,
        max_output_bytes=max_output_bytes,
        timeout_ms=timeout_ms,
        max_retry_attempts=0,
    )
    model_timeout = {"timeout_ms": max(timeout_ms, settings.agent_model_tool_timeout_ms)}
    model_read_budget = read_budget.model_copy(update=model_timeout)
    model_write_budget = write_budget.model_copy(update=model_timeout)
    default_redaction = ToolRedactionPolicy(
        input_keys=["authorization", "token", "password", "prompt", "question", "document_body"],
        output_keys=["authorization", "token", "password", "content", "text", "answer"],
    )

    specs = (
        ToolSpec(
            name="documents.list",
            description="List accessible documents for the active organization context.",
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        ToolSpec(
            name="documents.get",
            description="Read document metadata and lifecycle status for one document.",
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="documents.chunks.list",
            description="List chunk previews or full text for a document using pagination controls.",
            capability="documents.chunks.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        ToolSpec(
            name="search_documents",
            description="Search accessible documents by status, filename query, and pagination controls.",
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
            cacheable_output=True,
        ),
        ToolSpec(
            name="get_document_detail",
            description="Get one accessible document detail record with lifecycle metadata.",
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="list_document_chunks",
            description="List paginated chunk previews for one accessible indexed document.",
            capability="documents.chunks.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        ToolSpec(
            name="answer_from_context",
            description="Produce a grounded answer with citations and confidence from accessible documents.",
            capability="chat.answer",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=model_read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="summarize_document",
            description="Generate a grounded summary for one accessible indexed document.",
            capability="documents.summary.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=model_read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="compare_documents",
            description="Compare accessible indexed documents and return grounded similarities and differences.",
            capability="documents.compare.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=model_read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="chat.answer",
            description="Run a grounded chat answer query and return citations and confidence.",
            capability="chat.answer",
            effect_policy=ToolEffectPolicy.side_effect,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api],
            budget=model_write_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="evaluations.run",
            description="Queue an evaluation run for an evaluation set with a retrieval configuration.",
            capability="evaluations.run",
            effect_policy=ToolEffectPolicy.side_effect,
            required_roles=[OrganizationRole.owner.value, OrganizationRole.admin.value],
            approval_required=True,
            surfaces=[ToolSurface.api],
            budget=write_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="pipeline.runs.get",
            description="Read pipeline run and node details for observability and debugging.",
            capability="pipeline.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="documents.reindex",
            description="Queue a document re-index action for owner and admin roles.",
            capability="documents.reindex",
            effect_policy=ToolEffectPolicy.side_effect,
            required_roles=[OrganizationRole.owner.value, OrganizationRole.admin.value],
            approval_required=True,
            surfaces=[ToolSurface.api],
            budget=write_budget,
            redaction=default_redaction,
        ),
        ToolSpec(
            name="documents.delete",
            description="Delete a document and dependent retrieval artifacts for owner and admin roles.",
            capability="documents.delete",
            effect_policy=ToolEffectPolicy.side_effect,
            required_roles=[OrganizationRole.owner.value, OrganizationRole.admin.value],
            approval_required=True,
            surfaces=[ToolSurface.api],
            budget=write_budget,
            redaction=default_redaction,
        ),
        # R13-02: compact read-only navigation tools for ``tool_loop`` runs. API only: the
        # MCP surface keeps its tool set (``ToolSpec.surfaces``).
        ToolSpec(
            name="list_documents",
            description=(
                "List accessible documents page by page with compact rows (ID, filename, "
                "file type, status, page count) and paging fields."
            ),
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        ToolSpec(
            name="get_document_outline",
            description=(
                "Outline one accessible document: its sections (or pages) in order with page "
                "ranges, chunk counts, and the first chunk ID of each, without chunk text."
            ),
            capability="documents.chunks.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
            cacheable_output=True,
        ),
        ToolSpec(
            name="read_chunks",
            description=(
                "Read the text of accessible indexed chunks by chunk ID, capped per call by "
                "AGENT_READ_CHUNKS_MAX_TOKENS; unknown or inaccessible IDs are listed as "
                "unavailable."
            ),
            capability="documents.chunks.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        # R14-09: document relationship graph reads, read-only and MCP-exposed. Capability
        # ``documents.read`` (relations are document metadata); the handlers also require
        # the ``graph:view`` permission, as the relation API does.
        ToolSpec(
            name="get_related_documents",
            description=(
                "List documents related to one accessible document in the relationship graph "
                "(references, versions, duplicates, similar content), page by page, with the "
                "relation type, a reason code, and scores; no chunk text."
            ),
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
            truncatable_output=True,
        ),
        ToolSpec(
            name="explain_relation",
            description=(
                "Explain how two accessible documents are related: the shortest relation path "
                "(at most three hops) with the relation type and a reason code for each step."
            ),
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api, ToolSurface.mcp],
            budget=read_budget,
            redaction=default_redaction,
        ),
    )
    steps = workflow_tool_specs(read_budget=read_budget, model_budget=model_read_budget)
    return tuple(_with_model_texts(spec) for spec in (*specs, *steps))


def _with_model_texts(spec: ToolSpec) -> ToolSpec:
    """The spec with its model description and result summary schema (R13-02)."""
    if spec.name not in MODEL_DESCRIPTIONS:
        return spec
    return spec.model_copy(
        update={
            "model_description": MODEL_DESCRIPTIONS[spec.name],
            "result_summary_schema": RESULT_SUMMARY_SCHEMAS[spec.name],
        }
    )
