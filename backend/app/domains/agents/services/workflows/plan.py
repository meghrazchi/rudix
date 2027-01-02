"""The fixed steps of a workflow run, and what one step hands to the next.

======================  ============================  =====================================
Step                    Tool                          What it does
======================  ============================  =====================================
``discover_documents``  ``search_documents``          only when no documents were chosen
``read_documents``      ``workflow_read_documents``   best passages of every document
``draft_sections``      ``workflow_draft_sections``   one model call, all sections
``check_sources``       ``workflow_check_sources``    keeps only what a source supports
``build_report``        ``workflow_build_report``     puts the report together, no model
======================  ============================  =====================================

Each step gets only the output of the steps before it, so a run that continues after a crash
or a retry rebuilds its state from the stored steps and never repeats a finished one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domains.agents.schemas.runtime import AgentRuntimeRequest, PlannedToolSelection
from app.domains.agents.services.workflows.definitions import WORKFLOWS

READ_TOOL = "workflow_read_documents"
DRAFT_TOOL = "workflow_draft_sections"
CHECK_TOOL = "workflow_check_sources"
REPORT_TOOL = "workflow_build_report"
WORKFLOW_TOOLS = frozenset({READ_TOOL, DRAFT_TOOL, CHECK_TOOL, REPORT_TOOL})

# Output key of each tool that the next step works on.
_HANDED_ON = {READ_TOOL: "reading", DRAFT_TOOL: "drafts", CHECK_TOOL: "sections"}
# Arguments that can be large; a step stores only their names, the data is in the step before.
_BULKY_ARGUMENTS = frozenset(_HANDED_ON.values())


@dataclass
class WorkflowState:
    """Results of the finished steps, by output key."""

    results: dict[str, Any] = field(default_factory=dict)


def build_workflow_plan(
    request: AgentRuntimeRequest, *, find: PlannedToolSelection
) -> list[PlannedToolSelection]:
    """The plan of ``request.workflow_type``; ``find`` is the shared document search."""
    base = {
        "workflow_type": request.workflow_type,
        "question": request.question or request.objective,
    }
    steps = [] if request.document_ids or _is_narrowed(request) else [find]
    steps += [
        PlannedToolSelection(
            step_name="read_documents",
            tool_name=READ_TOOL,
            arguments=dict(base),
            rationale="Read the passages of each document that matter for the task.",
        ),
        PlannedToolSelection(
            step_name="draft_sections",
            tool_name=DRAFT_TOOL,
            arguments=dict(base),
            rationale="Write the report from these passages only.",
        ),
        PlannedToolSelection(
            step_name="check_sources",
            tool_name=CHECK_TOOL,
            arguments=dict(base),
            rationale="Check every statement against its source and remove what has none.",
        ),
        PlannedToolSelection(
            step_name="build_report",
            tool_name=REPORT_TOOL,
            arguments=dict(base),
            rationale="Put the report and its list of sources together.",
        ),
    ]
    return steps


def _is_narrowed(request: AgentRuntimeRequest) -> bool:
    """The person chose where to look. Without a readable document there, the run ends with a
    clear message; it never looks elsewhere instead."""
    scope = request.source_scope
    return scope is not None and bool(scope.model_dump(exclude_defaults=True))


def resolve_workflow_arguments(
    selection: PlannedToolSelection,
    *,
    question: str,
    state: WorkflowState,
    document_ids: list[str],
) -> dict[str, Any]:
    # The stored plan of a run that continues holds no question text (it is redacted).
    arguments = {**selection.arguments, "question": question}
    definition = WORKFLOWS[str(arguments["workflow_type"])]
    if selection.tool_name == READ_TOOL:
        _need_documents(len(document_ids), definition.min_documents)
        return {**arguments, "document_ids": document_ids}
    reading = state.results.get("reading") or {}
    if selection.tool_name == DRAFT_TOOL:
        documents = reading.get("documents") or []
        _need_documents(len(documents), definition.min_documents)
        return {**arguments, "reading": reading}
    if selection.tool_name == CHECK_TOOL:
        return {**arguments, "drafts": state.results.get("drafts") or [], "reading": reading}
    return {**arguments, "sections": state.results.get("sections") or [], "reading": reading}


def _need_documents(found: int, needed: int) -> None:
    if found >= needed:
        return
    if needed > 1:
        raise ValueError("This task needs at least two documents you can open")
    raise ValueError("No accessible indexed documents were found for this request")


def observe_workflow_step(tool_name: str, output: dict[str, Any], *, state: WorkflowState) -> None:
    key = _HANDED_ON.get(tool_name)
    if key is not None:
        state.results[key] = output.get(key)


def stored_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """What the step row keeps: results of earlier steps are not written a second time."""
    if tool_name not in WORKFLOW_TOOLS:
        return arguments
    return {
        name: "from_previous_step" if name in _BULKY_ARGUMENTS else value
        for name, value in arguments.items()
    }
