"""Tool set selection for ``tool_loop`` runs (R13-02): question classes, the filters, the
set size, org-disabled tools, feature flags, and the selection a run stores."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import (
    AgentRuntimeMode,
    AgentRuntimeRequest,
    ToolCall,
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import ToolRegistry, build_default_tool_specs
from app.domains.agents.services import tool_loop_setup as loop_setup
from app.domains.agents.services import tool_selector as selector_module
from app.domains.agents.services.tool_input_schemas import input_schema_for
from app.domains.agents.services.tool_selector import (
    CLASS_PRIORITIES,
    LOOP_TOOL_NAMES,
    MAX_TOOLS,
    MIN_TOOLS,
    QuestionClass,
    ToolSelectionInput,
    ToolSelectionRule,
    classify_request,
    flags_to_resolve,
    provider_tool,
    select_tools,
    spec_tokens,
)
from app.models import Organization

pytestmark = pytest.mark.isolation


def _handler(call: ToolCall, principal: AuthenticatedPrincipal) -> dict[str, Any]:
    del call, principal
    return {}


def _full_registry(**spec_updates: dict[str, Any]) -> ToolRegistry:
    """Every default spec, each loop tool with a stub handler; ``spec_updates`` by name."""
    registry = ToolRegistry()
    for spec in build_default_tool_specs():
        updated = spec.model_copy(update=spec_updates.get(spec.name, {}))
        if spec.name in LOOP_TOOL_NAMES:
            registry.register_tool(spec=updated, handler=_handler)
        else:
            registry.register_spec(updated)
    return registry


def _input(
    question: str = "What is the notice period?",
    *,
    mode: AgentRuntimeMode = AgentRuntimeMode.auto,
    scoped: int = 0,
    roles: tuple[str, ...] = ("viewer",),
    **kwargs: Any,
) -> ToolSelectionInput:
    return ToolSelectionInput(
        question=question,
        mode=mode,
        scoped_document_count=scoped,
        roles=frozenset(roles),
        spec_max_tokens=kwargs.pop("spec_max_tokens", 200),
        **kwargs,
    )


# --- question classes --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("question", "mode", "scoped", "expected"),
    [
        ("What is the notice period?", AgentRuntimeMode.auto, 0, QuestionClass.lookup),
        ("Anything", AgentRuntimeMode.compare, 0, QuestionClass.compare),
        ("Anything", AgentRuntimeMode.summarize, 0, QuestionClass.summarize),
        ("How does plan A differ from plan B?", AgentRuntimeMode.auto, 0, QuestionClass.compare),
        ("What changed?", AgentRuntimeMode.answer, 2, QuestionClass.compare),
        (
            "Which teams own billing? Who approves refunds? When are invoices sent?",
            AgentRuntimeMode.auto,
            0,
            QuestionClass.research,
        ),
    ],
)
def test_classify_request(
    question: str, mode: AgentRuntimeMode, scoped: int, expected: QuestionClass
) -> None:
    assert classify_request(question, mode, scoped) is expected


# --- selection ---------------------------------------------------------------------------


def test_every_class_gets_three_to_six_tools_led_by_its_grounded_tool() -> None:
    registry = _full_registry()
    grounded = {
        QuestionClass.lookup: "answer_from_context",
        QuestionClass.research: "answer_from_context",
        QuestionClass.summarize: "summarize_document",
        QuestionClass.compare: "compare_documents",
    }
    questions = {
        QuestionClass.lookup: ("What is the notice period?", AgentRuntimeMode.auto),
        QuestionClass.research: (
            "Who owns billing? Who approves refunds? When are invoices sent?",
            AgentRuntimeMode.auto,
        ),
        QuestionClass.summarize: ("Summarize it", AgentRuntimeMode.summarize),
        QuestionClass.compare: ("Compare them", AgentRuntimeMode.compare),
    }
    for question_class, (question, mode) in questions.items():
        selection = select_tools(registry, _input(question, mode=mode))
        assert selection.question_class is question_class
        assert MIN_TOOLS <= len(selection.tool_names) <= MAX_TOOLS
        assert grounded[question_class] in selection.tool_names
        assert list(selection.tool_names) == sorted(selection.tool_names)
        assert set(selection.tool_names) <= set(CLASS_PRIORITIES[question_class])


def test_lookup_without_scope_selection_and_exclusion_reasons() -> None:
    selection = select_tools(_full_registry(), _input())
    assert selection.tool_names == (
        "answer_from_context",
        "get_document_outline",
        "read_chunks",
        "search_documents",
    )
    assert selection.excluded == {
        "compare_documents": "not_selected",
        # R14-09: the path tool needs the enterprise graph (off by default); the relations
        # between documents need the organization's graph flag only.
        "explain_relation": "unavailable",
        "get_related_documents": "feature_flag",
        "get_document_detail": "scope",
        "list_document_chunks": "not_selected",
        "list_documents": "not_selected",
        "summarize_document": "not_selected",
    }


def test_scoped_requests_drop_discovery_tools_and_offer_document_detail() -> None:
    selection = select_tools(_full_registry(), _input(scoped=1))
    assert "search_documents" not in selection.tool_names
    assert "get_document_detail" in selection.tool_names
    assert selection.excluded["search_documents"] == "scope"
    assert selection.excluded["list_documents"] == "scope"


def test_research_without_scope_selects_six_tools() -> None:
    selection = select_tools(
        _full_registry(),
        _input("Who owns billing? Who approves refunds? When are invoices sent?"),
    )
    assert selection.question_class is QuestionClass.research
    assert len(selection.tool_names) == MAX_TOOLS
    assert "compare_documents" in selection.tool_names
    assert selection.excluded["summarize_document"] == "not_selected"


def test_the_set_is_capped_at_the_maximum(monkeypatch: pytest.MonkeyPatch) -> None:
    priorities = dict(CLASS_PRIORITIES)
    priorities[QuestionClass.lookup] = LOOP_TOOL_NAMES
    monkeypatch.setattr(selector_module, "CLASS_PRIORITIES", priorities)
    selection = select_tools(_full_registry(), _input())
    assert len(selection.tool_names) == MAX_TOOLS
    assert list(selection.excluded.values()).count("not_selected") == 2


def test_role_surface_side_effect_org_disabled_and_missing_tools_are_excluded() -> None:
    registry = _full_registry(
        answer_from_context={"required_roles": ["owner"]},
        read_chunks={"surfaces": [ToolSurface.mcp]},
        search_documents={"effect_policy": ToolEffectPolicy.side_effect},
    )
    registry._handlers.pop("get_document_outline")
    selection = select_tools(registry, _input(disabled_tool_names=frozenset({"compare_documents"})))
    assert selection.excluded["answer_from_context"] == "role"
    assert selection.excluded["read_chunks"] == "surface"
    assert selection.excluded["search_documents"] == "side_effect"
    assert selection.excluded["get_document_outline"] == "unavailable"
    assert selection.excluded["compare_documents"] == "org_disabled"
    # Fewer than the minimum remain in the class list: other eligible tools fill the set.
    assert selection.tool_names == (
        "list_document_chunks",
        "list_documents",
        "summarize_document",
    )


def test_the_mcp_surface_selects_only_tools_open_on_it() -> None:
    selection = select_tools(_full_registry(), _input(surface=ToolSurface.mcp))
    for name in ("read_chunks", "get_document_outline", "list_documents"):
        assert selection.excluded[name] == "surface"


def test_a_specification_over_the_token_budget_is_not_offered() -> None:
    spec = _full_registry().get_spec("answer_from_context")
    assert spec is not None
    schema = input_schema_for("answer_from_context")
    assert schema is not None
    budget = spec_tokens(provider_tool(spec, schema))
    assert (
        "answer_from_context"
        in select_tools(_full_registry(), _input(spec_max_tokens=budget)).tool_names
    )
    longer = _full_registry(answer_from_context={"model_description": "Answer. " * 30})
    selection = select_tools(longer, _input(spec_max_tokens=budget))
    assert selection.excluded["answer_from_context"] == "spec_budget"
    assert select_tools(_full_registry(), _input(spec_max_tokens=10)).tool_names == ()


def test_feature_flagged_tools_need_the_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = dict(selector_module.LOOP_TOOL_RULES)
    rules["read_chunks"] = ToolSelectionRule(feature_flag="feature_enable_graph_rag")
    monkeypatch.setattr(selector_module, "LOOP_TOOL_RULES", rules)
    assert flags_to_resolve() == ("feature_enable_graph_rag", "graph_rag")
    off = select_tools(_full_registry(), _input())
    assert off.excluded["read_chunks"] == "feature_flag"
    on = select_tools(
        _full_registry(), _input(enabled_feature_flags=frozenset({"feature_enable_graph_rag"}))
    )
    assert "read_chunks" in on.tool_names


def test_only_the_relation_tools_need_a_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    assert flags_to_resolve() == ("graph_rag",)
    monkeypatch.setattr(settings, "document_relations_enabled", False)
    assert flags_to_resolve() == ()


# --- the run's selection with the organization's policy ----------------------------------


def _principal(org: UUID, role: str = "viewer") -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id="11111111-2222-4333-8444-555555555555",
        organization_id=str(org),
        email=None,
        roles=[role],
        auth_provider="app",
    )


@pytest.mark.asyncio
async def test_org_disabled_tools_apply_to_their_organization_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org_a = Organization(name="Selector Org A", slug="selector-org-a")
    org_b = Organization(name="Selector Org B", slug="selector-org-b")
    db_session.add_all([org_a, org_b])
    await db_session.flush()
    await AgentToolPolicyRepository().upsert(
        db_session,
        organization_id=org_a.id,
        tool_name="read_chunks",
        updated_by_user_id=None,
        enabled=False,
        approval_required=None,
        required_roles=None,
        max_calls_per_run=None,
        max_input_bytes=None,
        max_output_bytes=None,
        timeout_ms=None,
        max_retry_attempts=None,
    )
    rt: Any = type("_Rt", (), {"_registry": _full_registry()})()
    request = AgentRuntimeRequest(objective="What is the notice period?")

    async def _select(org: UUID) -> Any:
        return await loop_setup.select_run_tools(
            rt,
            session=db_session,
            organization_id=org,
            principal=_principal(org),
            request=request,
            scoped_document_count=0,
        )

    selection_a = await _select(org_a.id)
    assert "read_chunks" not in selection_a.tool_names
    assert selection_a.excluded["read_chunks"] == "org_disabled"
    selection_b = await _select(org_b.id)
    assert "read_chunks" in selection_b.tool_names

    # A flagged tool is offered only where the organization's flag resolves on.
    rules = dict(selector_module.LOOP_TOOL_RULES)
    rules["get_document_outline"] = ToolSelectionRule(feature_flag="feature_enable_graph_rag")
    monkeypatch.setattr(selector_module, "LOOP_TOOL_RULES", rules)
    seen: list[UUID] = []

    async def _is_enabled(
        self: Any, session: Any, *, organization_id: UUID, flag_name: str
    ) -> bool:
        del self, session, flag_name
        seen.append(organization_id)
        return organization_id == org_b.id

    monkeypatch.setattr(loop_setup.FeatureFlagService, "is_enabled", _is_enabled)
    assert (await _select(org_a.id)).excluded["get_document_outline"] == "feature_flag"
    assert "get_document_outline" in (await _select(org_b.id)).tool_names
    # Two flags for each organization: this tool's and the relation tools'.
    assert seen == [org_a.id, org_a.id, org_b.id, org_b.id]


def test_selection_carries_no_question_text() -> None:
    question = "What is the salary of Jane Doe in contract 42?"
    selection = select_tools(_full_registry(), _input(question))
    assert "Jane" not in repr(selection)


def test_tool_spec_falls_back_to_the_long_description() -> None:
    spec = ToolSpec(
        name="custom_tool",
        description="A longer description for documentation.",
        capability="documents.read",
        effect_policy=ToolEffectPolicy.read_only,
    )
    assert spec.text_for_model == spec.description
    short = spec.model_copy(update={"model_description": "Short text."})
    assert short.text_for_model == "Short text."
