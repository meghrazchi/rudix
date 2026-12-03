"""Tool specifications of ``tool_loop`` runs (R13-02): model descriptions, result summary
schemas, the specification token budget, the static prefix snapshot, and MCP exposure.

The prefix snapshot fails on any change to the system rules or to a loop tool's name, model
description, or input schema. Such a change resets every provider prompt cache, so make it
on purpose: update ``tests/snapshots/agent_tool_loop_prefix.json`` and ``PREFIX_CACHE_KEY``
in the same commit and say why in the commit message.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.core.config import settings
from app.domains.agents.schemas import ToolSpec, ToolSurface
from app.domains.agents.services import ToolRegistry, build_default_tool_specs
from app.domains.agents.services.tool_input_schemas import input_schema_for
from app.domains.agents.services.tool_loop_setup import (
    prefix_cache_key,
    provider_tools,
    serialize_prefix,
)
from app.domains.agents.services.tool_model_texts import (
    MODEL_DESCRIPTIONS,
    RESULT_SUMMARY_SCHEMAS,
)
from app.domains.agents.services.tool_selector import (
    LOOP_TOOL_NAMES,
    provider_tool,
    spec_tokens,
)
from app.mcp.server import _build_mcp_registry

SNAPSHOT = Path(__file__).parent / "snapshots" / "agent_tool_loop_prefix.json"
PREFIX_CACHE_KEY = "agent-76007f7d0c1d3a2064d7915529be85f1"
MODEL_DESCRIPTION_MAX_CHARS = 90
NEW_TOOLS = ("get_document_outline", "list_documents", "read_chunks")


def _loop_specs() -> dict[str, ToolSpec]:
    return {spec.name: spec for spec in build_default_tool_specs() if spec.name in LOOP_TOOL_NAMES}


def test_every_loop_tool_has_a_short_model_description_and_a_summary_schema() -> None:
    specs = _loop_specs()
    assert set(specs) == set(LOOP_TOOL_NAMES) == set(MODEL_DESCRIPTIONS)
    assert set(RESULT_SUMMARY_SCHEMAS) == set(LOOP_TOOL_NAMES)
    for name, spec in specs.items():
        # The copy with model texts still passes the spec's own validation.
        assert ToolSpec.model_validate(spec.model_dump()) == spec
        assert spec.model_description == MODEL_DESCRIPTIONS[name]
        assert spec.text_for_model.endswith(".")
        assert spec.text_for_model.count(". ") == 0  # one sentence
        assert len(spec.text_for_model) <= MODEL_DESCRIPTION_MAX_CHARS
        summary = spec.result_summary_schema
        assert summary is not None and summary["type"] == "object"


def test_every_loop_tool_specification_fits_the_token_budget() -> None:
    for name, spec in _loop_specs().items():
        schema = input_schema_for(name)
        assert schema is not None
        tokens = spec_tokens(provider_tool(spec, schema))
        assert tokens <= settings.agent_tool_spec_max_tokens, (name, tokens)


def test_static_prefix_matches_the_snapshot() -> None:
    registry = ToolRegistry(specs=build_default_tool_specs())
    tools = provider_tools(registry, LOOP_TOOL_NAMES)
    assert [tool.name for tool in tools] == sorted(LOOP_TOOL_NAMES)
    prefix = serialize_prefix(tools)
    assert json.loads(prefix) == json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert prefix_cache_key(tools) == PREFIX_CACHE_KEY
    # Specification budgets are not part of the prefix.
    small = ToolRegistry(specs=build_default_tool_specs(max_calls_per_run=3, timeout_ms=500))
    assert prefix_cache_key(provider_tools(small, LOOP_TOOL_NAMES)) == PREFIX_CACHE_KEY


def test_new_tools_are_api_only_and_the_mcp_tool_set_is_unchanged() -> None:
    specs = _loop_specs()
    for name in NEW_TOOLS:
        assert specs[name].surfaces == [ToolSurface.api]
    _build_mcp_registry.cache_clear()
    try:
        names = set(_build_mcp_registry().list_tool_names())
    finally:
        _build_mcp_registry.cache_clear()
    # R14-09: the graph relation tools are read-only and MCP-exposed by design.
    assert names == {
        "answer_from_context",
        "compare_documents",
        "explain_relation",
        "get_document_detail",
        "get_related_documents",
        "list_document_chunks",
        "search_documents",
        "summarize_document",
    }
