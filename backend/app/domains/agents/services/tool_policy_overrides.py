"""Organization tool policy overrides applied on every tool call (F173, R13-05).

``AgentToolExecutor`` resolves the calling organization's override for the tool before it
authorizes the call, so the admin policy (``PUT /admin/agent-policy/tools/{name}``) governs
agent workspace runs (``plan`` and ``tool_loop``), MCP calls, and chat-initiated runs alike:

- ``enabled = false``: the call is refused with ``tool_unavailable``;
- ``required_roles`` and ``approval_required`` replace the tool's own for read-only tools.
  For side-effect tools an override only tightens the platform baseline
  (``effective_approval``, ``effective_roles``): approval stays on when the tool requires it, and the
  override's roles are narrowed to the tool's own (roles outside them are ignored, and an
  override with none of them keeps the tool's roles). ``AgentPolicyService`` also rejects
  such loosening overrides on write;
- the budget fields (calls per run, input and output bytes, timeout, retries) replace the
  tool's own budget, capped at the deployment ceilings (``AGENT_TOOL_MAX_CALLS_PER_RUN``,
  ``AGENT_TOOL_MAX_INPUT_BYTES``, ``AGENT_TOOL_MAX_OUTPUT_BYTES``, ``AGENT_TOOL_TIMEOUT_MS``
  or, for tools that call a model, ``AGENT_MODEL_TOOL_TIMEOUT_MS``,
  ``AGENT_TOOL_MAX_RETRY_ATTEMPTS``): an override can lower a budget below the environment
  limit, never raise it above.

Overrides are read through ``AgentToolPolicyRepository.overrides_cached`` (one cache entry
per organization, invalidated on any override write). A call with a database session uses
it; session-less adapters (MCP) open one through ``session_factory`` and bind the calling
organization to it first, so the strict row-level security of
``agent_tool_policy_overrides`` returns that organization's rows. When that lookup fails
for a session-less call, the error is logged and the tool's own specification applies, the
same rule as the MCP trust guard's policy lookup; the handlers of those tools need the same
database, so they fail in that case too.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.db.tenant_context import apply_tenant_context, bind_session_tenant, tenant_context_scope
from app.domains.agents.repositories.agent_policy import AgentToolPolicyRepository
from app.domains.agents.schemas import ToolEffectPolicy, ToolSpec
from app.domains.agents.schemas.agent_policy import OrgToolPolicyOverride
from app.domains.agents.services.tool_registry import tool_timeout_ceiling_ms

_logger = get_logger("services.agent.tool_policy")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class ToolDisabledError(Exception):
    """The organization disabled this tool (F173 override)."""


def _override_budget(override: OrgToolPolicyOverride) -> dict[str, int]:
    """The override's budget fields, each capped at the deployment ceiling."""
    pairs = (
        ("max_calls_per_run", override.max_calls_per_run, settings.agent_tool_max_calls_per_run),
        ("max_input_bytes", override.max_input_bytes, settings.agent_tool_max_input_bytes),
        ("max_output_bytes", override.max_output_bytes, settings.agent_tool_max_output_bytes),
        ("timeout_ms", override.timeout_ms, tool_timeout_ceiling_ms(override.tool_name)),
        (
            "max_retry_attempts",
            override.max_retry_attempts,
            settings.agent_tool_max_retry_attempts,
        ),
    )
    return {field: min(value, ceiling) for field, value, ceiling in pairs if value is not None}


def effective_roles(spec: ToolSpec, override_roles: list[str] | None) -> list[str]:
    """The roles a call needs once an override's ``required_roles`` is applied.

    A side-effect tool's roles can only be narrowed: override roles the tool does not allow
    are dropped, and an override left with none keeps the tool's own roles.
    """
    if not override_roles:
        return list(spec.required_roles)
    if spec.effect_policy is not ToolEffectPolicy.side_effect:
        return list(override_roles)
    narrowed = [role for role in override_roles if role in spec.required_roles]
    return narrowed or list(spec.required_roles)


def effective_approval(spec: ToolSpec, override_approval: bool | None) -> bool:
    """Whether a call needs approval: a side-effect tool's own approval cannot be removed."""
    if override_approval is None:
        return spec.approval_required
    if spec.effect_policy is ToolEffectPolicy.side_effect:
        return spec.approval_required or override_approval
    return override_approval


def loosening_reason(
    spec: ToolSpec, *, approval_required: bool | None, required_roles: list[str] | None
) -> str | None:
    """Why an override would weaken a side-effect tool's baseline, or ``None``."""
    if spec.effect_policy is not ToolEffectPolicy.side_effect:
        return None
    if spec.approval_required and approval_required is False:
        return "approval cannot be turned off for a side-effect tool"
    widened = sorted(set(required_roles or ()) - set(spec.required_roles))
    if widened:
        return f"roles may not be widened for a side-effect tool: {', '.join(widened)}"
    return None


def apply_tool_override(spec: ToolSpec, override: OrgToolPolicyOverride | None) -> ToolSpec:
    """The specification a call runs under: the tool's own with the override applied."""
    if override is None:
        return spec
    budget = spec.budget.model_copy(update=_override_budget(override))
    return spec.model_copy(
        update={
            "budget": budget,
            "approval_required": effective_approval(spec, override.approval_required),
            "required_roles": effective_roles(spec, override.required_roles),
        }
    )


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
            with tenant_context_scope(org_uuid):
                async with self._session_factory() as own_session:
                    bind_session_tenant(own_session, org_uuid)
                    await apply_tenant_context(own_session)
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
