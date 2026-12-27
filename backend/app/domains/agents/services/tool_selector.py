"""Deterministic tool set selection for ``tool_loop`` runs (R13-02).

The tool set is chosen once, before the loop, and never changes during a run, so the static
prefix (system rules, tool specifications sorted by name) stays identical on every model
call of the run and across runs with the same set; changing tools mid-run would invalidate
the provider's prompt cache.

Selection, with no model call:

1. The question class: the request's mode when it is not ``auto`` (``compare``,
   ``summarize``); otherwise the deterministic classifier of R12-07
   (``question_complexity``): a comparison signal or two or more scoped documents is
   ``compare``, a ``complex`` question is ``research``, anything else ``lookup``.
2. Candidates in the class's priority order (``CLASS_PRIORITIES``).
3. A candidate is dropped, with a reason code in ``ToolSelection.excluded``, when it is not
   registered with a handler and an input schema, or needs the enterprise graph while it is
   off (``unavailable``, R14-09), is not read-only
   (``side_effect``), is not open on the surface (``surface``), none of the principal's roles
   may call it (``role``; an organization's ``required_roles`` override wins, R13-05), the
   organization disabled it (``org_disabled``, F173 overrides), it needs human approval
   while runs execute inline (``approval_inline``, R13-05: only a worker resumes a run
   paused for an approval, so with ``AGENT_RUN_EXECUTION=inline`` such a tool is not
   offered and a run cannot get stuck),
   its feature flag is off (``feature_flag``), the request's scope rules it out (``scope``:
   discovery tools when documents are scoped, scope-only tools when none are), or its
   serialized specification exceeds ``AGENT_TOOL_SPEC_MAX_TOKENS`` (``spec_budget``).
4. The first ``MAX_TOOLS`` survivors are kept. When fewer than ``MIN_TOOLS`` survive, other
   eligible loop tools fill the set in name order up to ``MIN_TOOLS``. Eligible tools left
   out are recorded as ``not_selected``.

The result is sorted by name. It holds tool names and reason codes only, never question
text, so it can go into step outputs, observations, and logs.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.core.config import settings
from app.core.settings.graph import document_relations_on
from app.domains.agents.schemas import AgentRuntimeMode, ToolEffectPolicy, ToolSpec, ToolSurface
from app.domains.agents.services.tool_input_schemas import input_schema_for
from app.domains.agents.services.tool_registry import ToolRegistry
from app.domains.ai.providers.protocols import ProviderToolSpec
from app.domains.chat.services.question_complexity import classify_question

MIN_TOOLS = 3
MAX_TOOLS = 6
CHARS_PER_TOKEN = 4


class QuestionClass(StrEnum):
    lookup = "lookup"
    research = "research"
    summarize = "summarize"
    compare = "compare"


@dataclass(frozen=True)
class ToolSelectionRule:
    """When a loop tool may be offered besides role, surface, and org policy."""

    feature_flag: str | None = None
    # Finds documents; dropped when the request already scopes documents.
    discovery: bool = False
    # Reads given documents' metadata only; offered only when documents are scoped.
    scoped_only: bool = False
    # R14-09: reads the document relationship graph; unavailable without the enterprise
    # graph (``ENTERPRISE_GRAPH_ENABLED``).
    requires_graph: bool = False
    # Reads relations between documents, which PostgreSQL holds without Neo4j.
    requires_relations: bool = False


LOOP_TOOL_RULES: dict[str, ToolSelectionRule] = {
    "answer_from_context": ToolSelectionRule(),
    "compare_documents": ToolSelectionRule(),
    # R14-09: the relation tools follow the organization-resolved graph flag (FEATURE_ENABLE_GRAPH_RAG).
    "explain_relation": ToolSelectionRule(feature_flag="graph_rag", requires_graph=True),
    "get_document_detail": ToolSelectionRule(scoped_only=True),
    "get_document_outline": ToolSelectionRule(),
    "get_related_documents": ToolSelectionRule(feature_flag="graph_rag", requires_relations=True),
    "list_document_chunks": ToolSelectionRule(),
    "list_documents": ToolSelectionRule(discovery=True),
    "read_chunks": ToolSelectionRule(),
    "search_documents": ToolSelectionRule(discovery=True),
    "summarize_document": ToolSelectionRule(),
}

# Every tool a ``tool_loop`` run may offer, by name.
LOOP_TOOL_NAMES: tuple[str, ...] = tuple(sorted(LOOP_TOOL_RULES))

# Candidates per class, most important first; the grounded tool of the class leads.
CLASS_PRIORITIES: dict[QuestionClass, tuple[str, ...]] = {
    QuestionClass.lookup: (
        "answer_from_context",
        "search_documents",
        "read_chunks",
        "get_document_detail",
        "get_document_outline",
        "get_related_documents",
    ),
    QuestionClass.research: (
        "answer_from_context",
        "search_documents",
        "read_chunks",
        "get_related_documents",
        "get_document_outline",
        "list_documents",
        "get_document_detail",
        "compare_documents",
    ),
    QuestionClass.summarize: (
        "summarize_document",
        "get_document_outline",
        "read_chunks",
        "answer_from_context",
        "search_documents",
        "get_document_detail",
    ),
    QuestionClass.compare: (
        "compare_documents",
        "answer_from_context",
        "explain_relation",
        "get_document_outline",
        "read_chunks",
        "search_documents",
        "get_document_detail",
        "list_documents",
    ),
}

EXCLUDED_UNAVAILABLE = "unavailable"
EXCLUDED_SIDE_EFFECT = "side_effect"
EXCLUDED_SURFACE = "surface"
EXCLUDED_ROLE = "role"
EXCLUDED_ORG_DISABLED = "org_disabled"
EXCLUDED_APPROVAL_INLINE = "approval_inline"
EXCLUDED_FEATURE_FLAG = "feature_flag"
EXCLUDED_SCOPE = "scope"
EXCLUDED_SPEC_BUDGET = "spec_budget"
EXCLUDED_NOT_SELECTED = "not_selected"


@dataclass(frozen=True)
class ToolSelectionInput:
    """What selection reads: never document text; the question only to classify it."""

    question: str
    mode: AgentRuntimeMode
    scoped_document_count: int
    roles: frozenset[str]
    spec_max_tokens: int
    surface: ToolSurface = ToolSurface.api
    disabled_tool_names: frozenset[str] = frozenset()
    enabled_feature_flags: frozenset[str] = frozenset()
    # R13-05: the organization's ``required_roles`` overrides (F173) by tool name.
    required_roles_overrides: Mapping[str, frozenset[str]] = field(default_factory=dict)
    # R13-05: the organization's ``approval_required`` overrides by tool name, and whether a
    # run paused for an approval can resume (worker execution); when not, such tools drop.
    approval_overrides: Mapping[str, bool] = field(default_factory=dict)
    approval_resumable: bool = True


@dataclass(frozen=True)
class ToolSelection:
    question_class: QuestionClass
    tool_names: tuple[str, ...]
    excluded: dict[str, str] = field(default_factory=dict)


def classify_request(
    question: str, mode: AgentRuntimeMode, scoped_document_count: int
) -> QuestionClass:
    """The question class a run's tool set is chosen for."""
    if mode is AgentRuntimeMode.compare:
        return QuestionClass.compare
    if mode is AgentRuntimeMode.summarize:
        return QuestionClass.summarize
    complexity = classify_question(question)
    if "comparison" in complexity.signals or scoped_document_count > 1:
        return QuestionClass.compare
    if complexity.level == "complex":
        return QuestionClass.research
    return QuestionClass.lookup


def provider_tool(spec: ToolSpec, parameters: Mapping[str, Any]) -> ProviderToolSpec:
    """The specification sent to the model: name, model description, input schema."""
    return ProviderToolSpec(name=spec.name, description=spec.text_for_model, parameters=parameters)


def serialize_tool(tool: ProviderToolSpec) -> str:
    """A tool's specification as it is hashed into the prefix cache key."""
    return json.dumps(
        {"name": tool.name, "description": tool.description, "parameters": tool.parameters},
        sort_keys=True,
        default=str,
    )


def spec_tokens(tool: ProviderToolSpec) -> int:
    """Estimated tokens of a tool's serialized specification (characters / 4, rounded up)."""
    return -(-len(serialize_tool(tool)) // CHARS_PER_TOKEN)


def _reachable(rule: ToolSelectionRule) -> bool:
    """What the tool reads exists in this deployment (Neo4j, or the stored relations)."""
    if rule.requires_graph:
        return settings.enterprise_graph_enabled
    return not rule.requires_relations or document_relations_on(settings)


def _exclusion(
    registry: ToolRegistry, name: str, rule: ToolSelectionRule, selection: ToolSelectionInput
) -> str | None:
    registered = registry.resolve(name)
    schema = input_schema_for(name)
    if registered is None or schema is None:
        return EXCLUDED_UNAVAILABLE
    if not _reachable(rule):
        return EXCLUDED_UNAVAILABLE
    spec = registered.spec
    if spec.effect_policy is not ToolEffectPolicy.read_only:
        return EXCLUDED_SIDE_EFFECT
    if selection.surface not in spec.surfaces:
        return EXCLUDED_SURFACE
    required_roles = selection.required_roles_overrides.get(name, frozenset(spec.required_roles))
    if selection.roles.isdisjoint(required_roles):
        return EXCLUDED_ROLE
    if name in selection.disabled_tool_names:
        return EXCLUDED_ORG_DISABLED
    needs_approval = selection.approval_overrides.get(name, spec.approval_required)
    if needs_approval and not selection.approval_resumable:
        return EXCLUDED_APPROVAL_INLINE
    if rule.feature_flag is not None and rule.feature_flag not in selection.enabled_feature_flags:
        return EXCLUDED_FEATURE_FLAG
    scoped = selection.scoped_document_count > 0
    if (rule.discovery and scoped) or (rule.scoped_only and not scoped):
        return EXCLUDED_SCOPE
    if spec_tokens(provider_tool(spec, schema)) > selection.spec_max_tokens:
        return EXCLUDED_SPEC_BUDGET
    return None


def select_tools(registry: ToolRegistry, selection: ToolSelectionInput) -> ToolSelection:
    """The run's tool set (sorted by name), its question class, and why others were left."""
    question_class = classify_request(
        selection.question, selection.mode, selection.scoped_document_count
    )
    excluded: dict[str, str] = {}
    eligible: list[str] = []
    for name in LOOP_TOOL_NAMES:
        reason = _exclusion(registry, name, LOOP_TOOL_RULES[name], selection)
        if reason is None:
            eligible.append(name)
        else:
            excluded[name] = reason
    chosen = [name for name in CLASS_PRIORITIES[question_class] if name in eligible][:MAX_TOOLS]
    for name in eligible:
        if len(chosen) >= MIN_TOOLS:
            break
        if name not in chosen:
            chosen.append(name)
    for name in eligible:
        if name not in chosen:
            excluded[name] = EXCLUDED_NOT_SELECTED
    return ToolSelection(
        question_class=question_class,
        tool_names=tuple(sorted(chosen)),
        excluded=dict(sorted(excluded.items())),
    )


def flags_to_resolve() -> tuple[str, ...]:
    """The feature flags any loop tool depends on (resolved per organization).

    Flags of tools whose data does not exist in this deployment are left out: those tools
    are unavailable anyway, so no flag lookup is spent on them.
    """
    return tuple(
        sorted(
            {
                rule.feature_flag
                for rule in LOOP_TOOL_RULES.values()
                if rule.feature_flag and _reachable(rule)
            }
        )
    )


__all__ = [
    "CLASS_PRIORITIES",
    "LOOP_TOOL_NAMES",
    "LOOP_TOOL_RULES",
    "MAX_TOOLS",
    "MIN_TOOLS",
    "QuestionClass",
    "ToolSelection",
    "ToolSelectionInput",
    "ToolSelectionRule",
    "classify_request",
    "flags_to_resolve",
    "provider_tool",
    "select_tools",
    "serialize_tool",
    "spec_tokens",
]
