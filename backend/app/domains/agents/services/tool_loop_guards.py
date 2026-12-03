"""Per-step guards of the ``tool_loop`` engine (R13-05).

- ``admit_tool_output``: the context-injection scan of ``tool_result_guard`` on every tool
  result before it enters the model context. Each result with withheld text is audited
  (``agent.tool_result.withheld``: tool, step, and the number of withheld fields; never the
  text) and counted in the run's ``blocked_document_instruction_signals``.
- ``RepeatedCalls``: a run-local memo of the results of successful read-only calls (R13-06: never a
  side-effect call), keyed by tool and normalized arguments. An identical call is answered from it without running the tool
  again and is counted; when the count reaches ``AGENT_TOOL_LOOP_MAX_REPEATED_CALLS`` the
  run ends like a budget stop (``budget_reached`` ``repeated_calls``: the last grounded
  answer, verified, or ``budget_exceeded`` without one). The memo lives in the run's
  conversation only; a resumed run starts a new one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.logging import log_agent_event
from app.domains.agents.services.tool_result_cache import call_identity
from app.domains.agents.services.tool_result_guard import scan_tool_output

if TYPE_CHECKING:
    from app.domains.agents.services.runtime import AgentRuntime
    from app.domains.agents.services.runtime_steps import StepLoop

REPEATED_CALLS = "repeated_calls"


async def admit_tool_output(
    rt: AgentRuntime,
    loop: StepLoop,
    *,
    tool_name: str,
    sequence: int,
    output: dict[str, Any],
) -> dict[str, Any]:
    """The tool result the model may see (flagged text withheld), audited when withheld."""
    if not settings.agent_document_instruction_guard_enabled:
        return output
    scan = scan_tool_output(output, guard=rt._safety_guard)
    if scan.withheld_fields == 0:
        return output
    loop.context.blocked_document_instruction_signals += scan.withheld_fields
    log_agent_event(
        event="agent.tool_result.withheld",
        organization_id=str(loop.organization_id),
        user_id=str(loop.user_id),
        run_id=str(loop.run_id),
        tool_name=tool_name,
        sequence=sequence,
        withheld_fields=scan.withheld_fields,
    )
    await rt._audit_service.record(
        loop.session,
        organization_id=loop.organization_id,
        user_id=loop.user_id,
        action="agent.tool_result.withheld",
        resource_type="agent_run",
        resource_id=loop.run_id,
        request_id=loop.request_id,
        metadata={
            "tool_name": tool_name,
            "sequence": sequence,
            "withheld_fields": scan.withheld_fields,
            "pattern_count": len(scan.reasons),
        },
        required=False,
    )
    return scan.output


def call_key(tool_name: str, arguments: dict[str, Any]) -> str:
    """A tool call's identity: the tool and its normalized arguments (R13-06)."""
    return call_identity(tool_name, arguments)


@dataclass
class RepeatedCalls:
    """Results of the run's successful calls, and how many identical calls were repeated."""

    results: dict[str, str] = field(default_factory=dict)
    count: int = 0

    def lookup(self, key: str) -> str | None:
        return self.results.get(key)

    def remember(self, key: str, content: str) -> None:
        self.results[key] = content

    def record_repeat(self) -> bool:
        """Count one repeated call; ``True`` when the run must end."""
        self.count += 1
        return self.count >= settings.agent_tool_loop_max_repeated_calls
