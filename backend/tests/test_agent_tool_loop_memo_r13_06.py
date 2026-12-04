"""The run-local memo keeps read-only results only (R13-06)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from app.domains.agents.schemas import (
    ToolEffectPolicy,
    ToolSpec,
    ToolSurface,
)
from app.domains.agents.services import ToolRegistry, tool_loop_step
from app.domains.agents.services.tool_loop_guards import RepeatedCalls, call_key
from app.domains.agents.services.tool_loop_step import run_tool_step


def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    for name, effect in (
        ("reader.lookup", ToolEffectPolicy.read_only),
        ("writer.apply", ToolEffectPolicy.side_effect),
    ):
        registry.register_tool(
            spec=ToolSpec(
                name=name,
                description="Memo test tool.",
                capability="memo.test",
                effect_policy=effect,
                required_roles=["viewer"],
                surfaces=[ToolSurface.api],
            ),
            handler=lambda call, principal: {},
        )
    return registry


class _Executor:
    async def execute(self, **_: Any) -> Any:
        return SimpleNamespace(error=None, output={"ok": True}, latency_ms=1)


class _Loop:
    def __init__(self) -> None:
        self.run_id, self.organization_id, self.user_id = uuid4(), uuid4(), uuid4()
        self.request_id = "req"
        self.session = None
        self.principal = None
        self.context = SimpleNamespace(tool_calls_executed=0)

    async def emit_step(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def save(self) -> None:
        return None


@pytest.mark.asyncio
@pytest.mark.parametrize(("name", "remembered"), [("reader.lookup", True), ("writer.apply", False)])
async def test_only_a_read_only_result_is_memoized(
    monkeypatch: pytest.MonkeyPatch, name: str, remembered: bool
) -> None:
    async def start(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(id=uuid4())

    async def finish(*args: Any, **kwargs: Any) -> None:
        return None

    async def admit(*args: Any, output: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return output

    monkeypatch.setattr(tool_loop_step, "_start_step", start)
    monkeypatch.setattr(tool_loop_step, "_finish_step", finish)
    monkeypatch.setattr(tool_loop_step, "admit_tool_output", admit)
    rt = SimpleNamespace(_registry=_registry(), _executor=_Executor())
    ctx = SimpleNamespace(
        loop=_Loop(), repeated=RepeatedCalls(), record_grounded=lambda *args: None
    )
    arguments = {"query": "policy"}

    outcome = await run_tool_step(
        rt,  # type: ignore[arg-type]
        ctx,  # type: ignore[arg-type]
        name=name,
        arguments=arguments,
        sequence=1,
    )

    assert outcome.content == '{"ok": true}'
    assert (ctx.repeated.lookup(call_key(name, arguments)) is not None) is remembered
