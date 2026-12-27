"""Tools that call a chat model have their own time limit."""

from __future__ import annotations

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.core.config import settings
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride
from app.domains.agents.services import build_default_tool_specs
from app.domains.agents.services.runtime_context import resolve_budget
from app.domains.agents.services.tool_policy_overrides import apply_tool_override
from app.domains.agents.services.tool_registry import MODEL_TOOL_NAMES


def _timeouts() -> dict[str, int]:
    specs = build_default_tool_specs(timeout_ms=settings.agent_tool_timeout_ms)
    return {spec.name: spec.budget.timeout_ms for spec in specs}


@pytest.mark.parametrize(
    ("tool", "model", "expected"), [(8000, 60_000, 60_000), (90_000, 60_000, 90_000)]
)
def test_only_model_tools_get_the_longer_limit(
    monkeypatch: pytest.MonkeyPatch, tool: int, model: int, expected: int
) -> None:
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", tool)
    monkeypatch.setattr(settings, "agent_model_tool_timeout_ms", model)
    timeouts = _timeouts()
    assert MODEL_TOOL_NAMES <= set(timeouts)
    for name, timeout_ms in timeouts.items():
        assert timeout_ms == (expected if name in MODEL_TOOL_NAMES else tool), name


@pytest.mark.parametrize(
    ("name", "ceiling"), [("answer_from_context", 60_000), ("documents.get", 8000)]
)
def test_an_override_lowers_the_limit_but_never_raises_it(
    monkeypatch: pytest.MonkeyPatch, name: str, ceiling: int
) -> None:
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", 8000)
    monkeypatch.setattr(settings, "agent_model_tool_timeout_ms", 60_000)
    spec = next(spec for spec in build_default_tool_specs() if spec.name == name)

    def limit(timeout_ms: int) -> int:
        override = OrgToolPolicyOverride(tool_name=name, timeout_ms=timeout_ms)
        return apply_tool_override(spec, override).budget.timeout_ms

    assert limit(300_000) == ceiling
    assert limit(5000) == 5000


def test_the_run_budget_leaves_room_for_one_model_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "agent_max_steps", 2)
    monkeypatch.setattr(settings, "agent_tool_timeout_ms", 8000)
    monkeypatch.setattr(settings, "agent_model_tool_timeout_ms", 60_000)
    assert resolve_budget(None).max_runtime_ms == 60_000
