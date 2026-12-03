"""Organization tool policy overrides applied on every tool call (F173, R13-05).

``AgentToolExecutor`` resolves the calling organization's override for the tool before it
authorizes the call, so the admin policy (``PUT /admin/agent-policy/tools/{name}``) governs
agent workspace runs (``plan`` and ``tool_loop``), MCP calls, and chat-initiated runs alike:

- ``enabled = false``: the call is refused with ``tool_unavailable``;
- ``required_roles`` and ``approval_required`` replace the tool's own;
- the budget fields (calls per run, input and output bytes, timeout, retries) replace the
  tool's own budget.

Overrides are read through ``AgentToolPolicyRepository.overrides_cached`` (one cache entry
per organization, invalidated on any override write). A call with a database session uses
it; session-less adapters (MCP) open one through ``session_factory``. When that lookup fails
for a session-less call, the error is logged and the tool's own specification applies, the
same rule as the MCP trust guard's policy lookup; the handlers of those tools need the same
database, so they fail in that case too.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import ToolSpec
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride

_logger = get_logger("services.agent.tool_policy")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class ToolDisabledError(Exception):
    """The organization disabled this tool (F173 override)."""


def apply_tool_override(spec: ToolSpec, override: OrgToolPolicyOverride | None) -> ToolSpec:
    """The specification a call runs under: the tool's own with the override applied."""
    if override is None:
        return spec
    budget = spec.budget.model_copy(
        update={
            field: value
            for field, value in (
                ("max_calls_per_run", override.max_calls_per_run),
                ("max_input_bytes", override.max_input_bytes),
                ("max_output_bytes", override.max_output_bytes),
                ("timeout_ms", override.timeout_ms),
                ("max_retry_attempts", override.max_retry_attempts),
            )
            if value is not None
        }
    )
    update: dict[str, object] = {"budget": budget}
    if override.required_roles:
        update["required_roles"] = list(override.required_roles)
    if override.approval_required is not None:
        update["approval_required"] = override.approval_required
    return spec.model_copy(update=update)


def _uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except (TypeError, ValueError):
        return None


class ToolPolicyResolver:
    """Loads the calling organization's override of one tool."""

    def __init__(
        self,
        *,
        repository: AgentToolPolicyRepository | None = None,
        session_factory: SessionFactory | None = None,
    ) -> None:
        self._repository = repository or AgentToolPolicyRepository()
        self._session_factory = session_factory

    async def override_for(
        self, session: AsyncSession | None, *, organization_id: str, tool_name: str
    ) -> OrgToolPolicyOverride | None:
        org_uuid = _uuid(organization_id)
        if org_uuid is None:
            return None
        if session is not None:
            overrides = await self._repository.overrides_cached(session, organization_id=org_uuid)
            return overrides.get(tool_name)
        if self._session_factory is None:
            return None
        try:
            async with self._session_factory() as own_session:
                overrides = await self._repository.overrides_cached(
                    own_session, organization_id=org_uuid
                )
        except Exception as exc:
            _logger.warning(
                "agent.tool_policy.lookup_failed",
                organization_id=organization_id,
                tool_name=tool_name,
                error=exc.__class__.__name__,
            )
            return None
        return overrides.get(tool_name)

    async def effective_spec(
        self, session: AsyncSession | None, *, spec: ToolSpec, organization_id: str
    ) -> ToolSpec:
        """``spec`` with the organization's override; raises ``ToolDisabledError``."""
        override = await self.override_for(
            session, organization_id=organization_id, tool_name=spec.name
        )
        if override is not None and not override.enabled:
            raise ToolDisabledError("Tool is disabled by organization policy")
        return apply_tool_override(spec, override)
