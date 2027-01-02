"""The kinds of agent tasks and the sections of their reports.

A workflow is data: the sections its report has, what to look for, and how many documents it
needs. Every kind runs the same steps (``plan.py``), so a new kind needs no new code. Steps are
fixed; no model chooses what happens next.

Section instructions go to the model next to the person's own words. They never ask for
statements about what a document does *not* say: such a statement has no source and would be
removed by the source check.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.domains.agents.schemas.runtime import AgentRuntimeMode, WorkflowType


@dataclass(frozen=True)
class WorkflowSection:
    key: str
    title: str
    instruction: str


@dataclass(frozen=True)
class WorkflowDefinition:
    workflow_type: WorkflowType
    mode: AgentRuntimeMode
    sections: tuple[WorkflowSection, ...]
    # Added to the search for passages, so that a short task still finds the right ones.
    search_hint: str
    min_documents: int = 1


_DEFINITIONS = (
    WorkflowDefinition(
        workflow_type="policy_comparison",
        search_hint="rules, limits, exceptions, scope, who it applies to",
        mode=AgentRuntimeMode.compare,
        min_documents=2,
        sections=(
            WorkflowSection(
                "differences",
                "Differences",
                "List the material differences between the documents. For each one, say what "
                "every document states about it and name the document.",
            ),
            WorkflowSection(
                "similarities",
                "In common",
                "List the rules or statements that at least two of the documents share.",
            ),
            WorkflowSection(
                "conflicts",
                "Contradictions",
                "List statements of the documents that contradict each other. Quote neither "
                "at length; name both documents.",
            ),
        ),
    ),
    WorkflowDefinition(
        workflow_type="audit_evidence_pack",
        search_hint="requirements, controls, records, test results, dates",
        mode=AgentRuntimeMode.compare,
        sections=(
            WorkflowSection(
                "requirements",
                "Requirements",
                "List the requirements, controls, or rules the documents state.",
            ),
            WorkflowSection(
                "evidence",
                "Evidence",
                "List the facts, records, dates, and results in the documents that show a "
                "requirement is met, and name the document of each.",
            ),
        ),
    ),
    WorkflowDefinition(
        workflow_type="contract_obligation_analysis",
        search_hint="obligations, deadlines, notice periods, penalties, liability, termination",
        mode=AgentRuntimeMode.compare,
        sections=(
            WorkflowSection(
                "obligations",
                "Obligations",
                "List the obligations, who has each one, and the document it stands in.",
            ),
            WorkflowSection(
                "deadlines",
                "Dates and deadlines",
                "List the dates, notice periods, terms, and deadlines.",
            ),
            WorkflowSection(
                "risks",
                "Penalties and liability",
                "List penalties, liability rules, and grounds for termination.",
            ),
        ),
    ),
    WorkflowDefinition(
        workflow_type="onboarding_faq_preparation",
        search_hint="first day, accounts, equipment, contacts, working hours, leave",
        mode=AgentRuntimeMode.summarize,
        sections=(
            WorkflowSection(
                "questions",
                "Questions and answers",
                "Write the questions a new colleague would ask, each followed by its answer.",
            ),
            WorkflowSection(
                "first_steps",
                "First steps",
                "List what a new colleague has to do first, in order.",
            ),
        ),
    ),
    WorkflowDefinition(
        workflow_type="connector_content_summarization",
        search_hint="main points, decisions, open tasks, owners",
        mode=AgentRuntimeMode.summarize,
        sections=(
            WorkflowSection("key_points", "Key points", "Summarize the most important points."),
            WorkflowSection(
                "decisions",
                "Decisions and tasks",
                "List decisions, open tasks, and who is responsible for them.",
            ),
        ),
    ),
    WorkflowDefinition(
        workflow_type="low_confidence_answer_investigation",
        search_hint="",
        mode=AgentRuntimeMode.answer,
        sections=(
            WorkflowSection(
                "supported", "What the documents say", "Answer with what the documents state."
            ),
            WorkflowSection(
                "uncertain",
                "Where the documents disagree",
                "List statements that are unclear, outdated by another document, or disagree.",
            ),
        ),
    ),
)

WORKFLOWS: dict[str, WorkflowDefinition] = {item.workflow_type: item for item in _DEFINITIONS}


# Holds the whole text when the model wrote no headings.
OVERVIEW = "overview"
TITLES = {
    OVERVIEW: "Result",
    **{section.key: section.title for item in _DEFINITIONS for section in item.sections},
}


def search_question(task: str, definition: WorkflowDefinition) -> str:
    return f"{task}\n{definition.search_hint}".strip()


def report_question(task: str, definition: WorkflowDefinition) -> str:
    """One question for the whole report: the passages are sent, and paid for, only once."""
    parts = "\n\n".join(f"## {item.title}\n{item.instruction}" for item in definition.sections)
    return (
        f"{task}\n\n"
        "Answer as a report with the headings below, in this order and unchanged, each on its "
        "own line. Under a heading, write short list items with one statement each. Put a "
        "statement under one heading only. Leave a heading out when the passages have nothing "
        "for it. Write the list items in the language of the task above.\n\n"
        f"{parts}"
    )
