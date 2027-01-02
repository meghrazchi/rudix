"""Specifications of the steps of a workflow run (``services/workflows``).

Read-only and API only: a workflow run calls them in its fixed order. Neither MCP nor the
model of a ``tool_loop`` run is offered them.
"""

from __future__ import annotations

from app.domains.agents.schemas import (
    ToolBudget,
    ToolEffectPolicy,
    ToolRedactionPolicy,
    ToolSpec,
    ToolSurface,
)
from app.models.enums import OrganizationRole

# A step gets the results of the steps before it. They never go to a model as they are.
_HANDED_ON_FACTOR = 4
# Stored calls keep no question and no second copy of what an earlier step returned.
_REDACTION = ToolRedactionPolicy(
    input_keys=["question", "reading", "drafts", "sections"],
    output_keys=["authorization", "token", "password"],
)


def workflow_tool_specs(
    *, read_budget: ToolBudget, model_budget: ToolBudget
) -> tuple[ToolSpec, ...]:
    size = read_budget.max_output_bytes * _HANDED_ON_FACTOR
    sizes = {"max_input_bytes": size, "max_output_bytes": size}

    def spec(name: str, description: str, budget: ToolBudget) -> ToolSpec:
        return ToolSpec(
            name=name,
            description=description,
            capability="documents.read",
            effect_policy=ToolEffectPolicy.read_only,
            required_roles=[role.value for role in OrganizationRole],
            surfaces=[ToolSurface.api],
            budget=budget.model_copy(update=sizes),
            redaction=_REDACTION,
        )

    return (
        spec(
            "workflow_read_documents",
            "Find the passages of each chosen document that matter for an agent task.",
            read_budget,
        ),
        spec(
            "workflow_draft_sections",
            "Write the report of an agent task from the passages that were read.",
            model_budget,
        ),
        spec(
            "workflow_check_sources",
            "Check every section of an agent task's report against the passages it cites.",
            model_budget,
        ),
        spec(
            "workflow_build_report",
            "Put the checked sections and their sources together as one report.",
            read_budget,
        ),
    )
