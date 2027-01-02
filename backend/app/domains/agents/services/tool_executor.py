from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.activity_sources import emit_tool_activity
from app.application.ai_security.outbound_guard import Verdict
from app.application.ai_security.outbound_points import check_tool_call
from app.auth.errors import AuthorizationError
from app.auth.models import AuthenticatedPrincipal
from app.core.llm_call_context import llm_task, llm_usage_ledger
from app.core.logging import get_logger, log_agent_event
from app.core.metrics import record_agent_tool_call
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.agents.repositories import AgentRunRepository, AgentRunWorkerRepository
from app.domains.agents.schemas import (
    ToolCall,
    ToolErrorCode,
    ToolResult,
    ToolSpec,
    authorize_tool_call,
    build_safe_tool_error_result,
    build_tool_success_result,
    redact_tool_payload,
    validate_tool_call_budget,
)
from app.domains.agents.services.tool_argument_guard import ensure_call_context
from app.domains.agents.services.tool_call_reuse import reusable_result
from app.domains.agents.services.tool_content_check import (
    ContentRefusedError,
    approval_claim,
    covers_content,
    needs_approval,
)
from app.domains.agents.services.tool_errors import ToolUnavailableError
from app.domains.agents.services.tool_policy_overrides import (
    ToolDisabledError,
    ToolPolicyResolver,
)
from app.domains.agents.services.tool_registry import ToolHandler, ToolRegistry
from app.domains.agents.services.tool_result_cache import open_slot
from app.domains.agents.services.workflows.plan import stored_arguments
from app.models.enums import AgentApprovalStatus, AgentToolCallStatus

_logger = get_logger("services.agent.tools")


def _parse_uuid(value: str) -> UUID | None:
    try:
        return UUID(value)
    except (TypeError, ValueError):
        return None


class ApprovalRequiredError(Exception):
    def __init__(
        self,
        *,
        approval_id: str,
        message: str = "Human approval is required before this tool can run.",
    ) -> None:
        super().__init__(message)
        self.approval_id = approval_id


class AgentToolExecutor:
    """Shared internal execution contract for API runtime and MCP adapters."""

    def __init__(
        self,
        *,
        registry: ToolRegistry,
        repository: AgentRunRepository | None = None,
        audit_service: AuditLogService | None = None,
        usage_repository: UsageRepository | None = None,
        policy_resolver: ToolPolicyResolver | None = None,
    ) -> None:
        self._registry = registry
        # R13-05: the organization's tool policy overrides (F173) apply to every call.
        self._policy_resolver = policy_resolver or ToolPolicyResolver()
        self._repository = repository or AgentRunRepository()
        self._worker_repository = AgentRunWorkerRepository()
        self._audit_service = audit_service or AuditLogService()
        self._usage_repository = usage_repository or UsageRepository()
        self._transient_call_counts: dict[tuple[str, str], int] = {}

    async def execute(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        principal: AuthenticatedPrincipal,
        request_id: str | None = None,
    ) -> ToolResult:
        # R11-10: the tool's usage row says which key paid for the model calls it made.
        with llm_usage_ledger():
            return await self._execute(
                session=session, call=call, principal=principal, request_id=request_id
            )

    async def _execute(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        principal: AuthenticatedPrincipal,
        request_id: str | None,
    ) -> ToolResult:
        registered = self._registry.resolve(call.tool_name)
        if registered is None:
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.tool_unavailable,
                safe_message="Tool is not registered or unavailable.",
                request_id=request_id,
                details={"tool_name": call.tool_name},
            )

        spec = registered.spec
        handler = registered.handler

        persisted_call_id: UUID | None = None
        checked: Verdict | None = None
        started_at_dt = datetime.now(tz=UTC)
        started_at_perf = perf_counter()

        try:
            # The principal's organization, never the call's: another organization's
            # policy is never read (the call is refused as cross-organization below).
            spec = await self._policy_resolver.effective_spec(
                session, spec=spec, organization_id=principal.organization_id or ""
            )
            ensure_call_context(spec, call, principal)
            authorize_tool_call(
                spec,
                call,
                principal,
                allow_missing_approval_id=True,
            )
            validate_tool_call_budget(spec, call)
            # R06-13: a side-effect call that already succeeded under this idempotency key
            # (a resumed worker run) returns its stored result instead of running again.
            reused = await reusable_result(
                self._worker_repository, session=session, spec=spec, call=call
            )
            if reused is not None:
                return reused
            await self._enforce_call_budget(session=session, call=call, spec=spec)
            # R19-07: the arguments are checked in the same step that runs the tool, also when
            # the call comes back with an approval.
            checked = await check_tool_call(
                session, spec=spec, call=call, principal=principal, request_id=request_id
            )
            if checked is not None and checked.refused:
                raise ContentRefusedError(checked)
            await self._enforce_approval_requirement(
                session=session,
                call=call,
                spec=spec,
                principal=principal,
                request_id=request_id,
                checked=checked,
            )

            persisted_call_id = await self._persist_started_tool_call(
                session=session,
                call=call,
                spec=spec,
                principal=principal,
                request_id=request_id,
                started_at=started_at_dt,
            )

            # R11-10: model calls made by the tool are traced as agent tool calls.
            # R13-06: a cacheable read-only tool serves a stored, already redacted output
            # to the same access (the checks above and the records below still run).
            cache_slot = await open_slot(session=session, spec=spec, call=call, principal=principal)
            if cache_slot.hit is not None:
                safe_output = cache_slot.hit
            else:
                with llm_task("agent_tool", user_id=principal.user_id):
                    raw_output = await self._run_with_timeout(
                        handler=handler,
                        call=call,
                        principal=principal,
                        timeout_ms=spec.budget.timeout_ms,
                    )
                safe_output = redact_tool_payload(spec, raw_output or {}, is_output=True)
                await cache_slot.store(safe_output)
            result = build_tool_success_result(
                spec,
                call,
                output=safe_output,
                latency_ms=int((perf_counter() - started_at_perf) * 1000),
            )
            result.cache_hit = cache_slot.hit is not None
            await self._persist_finished_tool_call(
                session=session,
                call=call,
                persisted_call_id=persisted_call_id,
                status=AgentToolCallStatus.succeeded.value,
                result=result,
                completed_at=datetime.now(tz=UTC),
            )
            await self._audit_tool_event(
                session=session,
                call=call,
                principal=principal,
                request_id=request_id,
                action="agent.tool_call.succeeded",
                metadata={
                    "tool_name": call.tool_name,
                    "surface": call.surface.value,
                    "effect_policy": spec.effect_policy.value,
                    "latency_ms": result.latency_ms,
                    "success": True,
                },
            )
            log_agent_event(
                event="agent.tool_call.succeeded",
                organization_id=call.organization_id,
                user_id=call.user_id,
                run_id=call.run_id,
                tool_name=call.tool_name,
                call_id=call.call_id,
                surface=call.surface.value,
                latency_ms=result.latency_ms,
            )
            record_agent_tool_call(
                call.tool_name, call.surface.value, spec.effect_policy.value, "success"
            )
            await self._record_tool_usage_event(
                session=session,
                call=call,
                request_id=request_id,
                success=True,
                error_code=None,
                latency_ms=result.latency_ms,
            )
            await emit_tool_activity(
                session,
                spec=spec,
                call=call,
                result=result,
                principal=principal,
                checked=checked.event if checked is not None else None,
            )
            return result
        except (
            ApprovalRequiredError,
            ContentRefusedError,
            ToolDisabledError,
            ToolUnavailableError,
            ValueError,
            AuthorizationError,
            TimeoutError,
        ) as exc:
            result = self._safe_failure_result(
                call=call,
                exc=exc,
                request_id=request_id,
                latency_ms=int((perf_counter() - started_at_perf) * 1000),
            )
            await self._persist_finished_tool_call(
                session=session,
                call=call,
                persisted_call_id=persisted_call_id,
                status=AgentToolCallStatus.failed.value,
                result=result,
                completed_at=datetime.now(tz=UTC),
            )
            await self._audit_tool_event(
                session=session,
                call=call,
                principal=principal,
                request_id=request_id,
                action="agent.tool_call.failed",
                metadata={
                    "tool_name": call.tool_name,
                    "surface": call.surface.value,
                    "effect_policy": spec.effect_policy.value,
                    "success": False,
                    "error_code": result.error.code.value if result.error else None,
                },
            )
            log_agent_event(
                event="agent.tool_call.failed",
                organization_id=call.organization_id,
                user_id=call.user_id,
                run_id=call.run_id,
                tool_name=call.tool_name,
                call_id=call.call_id,
                surface=call.surface.value,
                error_code=result.error.code.value if result.error else None,
                latency_ms=result.latency_ms,
            )
            record_agent_tool_call(
                call.tool_name,
                call.surface.value,
                spec.effect_policy.value,
                result.error.code.value if result.error else "failed",
            )
            await self._record_tool_usage_event(
                session=session,
                call=call,
                request_id=request_id,
                success=False,
                error_code=result.error.code.value if result.error else None,
                latency_ms=result.latency_ms,
            )
            await emit_tool_activity(
                session,
                spec=spec,
                call=call,
                result=result,
                principal=principal,
                checked=checked.event if checked is not None else None,
            )
            return result
        except Exception as exc:
            _logger.exception(
                "agent.tool_call.unhandled",
                tool_name=call.tool_name,
                call_id=call.call_id,
                run_id=call.run_id,
                request_id=request_id,
                error=exc.__class__.__name__,
            )
            result = build_safe_tool_error_result(
                call,
                code=ToolErrorCode.internal_error,
                safe_message="Tool execution failed unexpectedly.",
                request_id=request_id,
                retryable=False,
                details={"error": exc.__class__.__name__},
                latency_ms=int((perf_counter() - started_at_perf) * 1000),
            )
            await self._persist_finished_tool_call(
                session=session,
                call=call,
                persisted_call_id=persisted_call_id,
                status=AgentToolCallStatus.failed.value,
                result=result,
                completed_at=datetime.now(tz=UTC),
            )
            await self._audit_tool_event(
                session=session,
                call=call,
                principal=principal,
                request_id=request_id,
                action="agent.tool_call.failed",
                metadata={
                    "tool_name": call.tool_name,
                    "surface": call.surface.value,
                    "effect_policy": spec.effect_policy.value,
                    "success": False,
                    "error_code": result.error.code.value if result.error else None,
                },
            )
            log_agent_event(
                event="agent.tool_call.failed",
                organization_id=call.organization_id,
                user_id=call.user_id,
                run_id=call.run_id,
                tool_name=call.tool_name,
                call_id=call.call_id,
                surface=call.surface.value,
                error_code=result.error.code.value if result.error else None,
                latency_ms=result.latency_ms,
            )
            record_agent_tool_call(
                call.tool_name,
                call.surface.value,
                spec.effect_policy.value,
                result.error.code.value if result.error else "failed",
            )
            await self._record_tool_usage_event(
                session=session,
                call=call,
                request_id=request_id,
                success=False,
                error_code=result.error.code.value if result.error else None,
                latency_ms=result.latency_ms,
            )
            await emit_tool_activity(
                session,
                spec=spec,
                call=call,
                result=result,
                principal=principal,
                checked=checked.event if checked is not None else None,
            )
            return result

    async def _run_with_timeout(
        self,
        *,
        handler: ToolHandler,
        call: ToolCall,
        principal: AuthenticatedPrincipal,
        timeout_ms: int,
    ) -> dict[str, Any] | None:
        maybe_result = handler(call, principal)
        if asyncio.iscoroutine(maybe_result):
            try:
                awaited_result = await asyncio.wait_for(maybe_result, timeout=timeout_ms / 1000)
            except TimeoutError as exc:
                raise TimeoutError("Tool execution timed out") from exc
            if awaited_result is None:
                return None
            if not isinstance(awaited_result, dict):
                raise ValueError("Tool handler must return a JSON object dictionary")
            return awaited_result
        if maybe_result is None:
            return None
        if not isinstance(maybe_result, dict):
            raise ValueError("Tool handler must return a JSON object dictionary")
        return maybe_result

    async def _enforce_call_budget(
        self, *, session: AsyncSession | None, call: ToolCall, spec: ToolSpec
    ) -> None:
        key = (call.run_id, call.tool_name)
        existing_count = self._transient_call_counts.get(key, 0)
        if session is not None:
            run_uuid = _parse_uuid(call.run_id)
            org_uuid = _parse_uuid(call.organization_id)
            if run_uuid is not None and org_uuid is not None:
                existing_count = await self._repository.count_agent_tool_calls(
                    session,
                    agent_run_id=run_uuid,
                    organization_id=org_uuid,
                    tool_name=call.tool_name,
                )
        if existing_count >= spec.budget.max_calls_per_run:
            raise ValueError("Tool call budget exceeded for this run")
        self._transient_call_counts[key] = existing_count + 1

    async def _enforce_approval_requirement(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        spec: ToolSpec,
        principal: AuthenticatedPrincipal,
        request_id: str | None,
        checked: Verdict | None = None,
    ) -> None:
        by_content = needs_approval(checked)
        if not spec.approval_required and not by_content:
            return
        if session is None:
            raise AuthorizationError("Approval validation requires an active database session")
        run_uuid = _parse_uuid(call.run_id)
        org_uuid = _parse_uuid(call.organization_id)
        user_uuid = _parse_uuid(call.user_id)
        if run_uuid is None or org_uuid is None:
            raise AuthorizationError("run_id/organization_id must be valid UUID values")
        if call.approval_id is not None:
            payload = await self._approved_request(session, call, org_uuid, run_uuid)
            if not by_content or covers_content(payload, call):
                return
            # Approved for other arguments, or before a policy asked for it.
        approval = await self._repository.create_agent_approval(
            session,
            organization_id=org_uuid,
            agent_run_id=run_uuid,
            status=AgentApprovalStatus.pending.value,
            requested_by_user_id=user_uuid,
            request_summary=f"Approval required for {call.tool_name}",
            request_payload={
                "tool_name": call.tool_name,
                "surface": call.surface.value,
                "arguments": redact_tool_payload(spec, call.arguments, is_output=False),
                **approval_claim(call, checked),
            },
        )
        await self._audit_service.record(
            session,
            organization_id=org_uuid,
            user_id=user_uuid,
            action="agent.approval.requested",
            resource_type="agent_approval",
            resource_id=approval.id,
            request_id=request_id,
            metadata={
                "tool_name": call.tool_name,
                "run_id": call.run_id,
                "principal_user_id": principal.user_id,
                "principal_org_id": principal.organization_id,
            },
            required=False,
        )
        log_agent_event(
            event="agent.approval.requested",
            organization_id=call.organization_id,
            user_id=call.user_id,
            run_id=call.run_id,
            tool_name=call.tool_name,
            approval_id=str(approval.id),
        )
        await self._record_approval_usage_event(
            session=session,
            organization_id=org_uuid,
            user_id=user_uuid,
            run_id=run_uuid,
            approval_id=approval.id,
            status=AgentApprovalStatus.pending.value,
            request_id=request_id,
            tool_name=call.tool_name,
        )
        raise ApprovalRequiredError(approval_id=str(approval.id))

    async def _approved_request(
        self, session: AsyncSession, call: ToolCall, org_uuid: UUID, run_uuid: UUID
    ) -> dict[str, Any]:
        """The request of the call's approval; raises when it does not allow the call."""
        approval_uuid = _parse_uuid(call.approval_id or "")
        if approval_uuid is None:
            raise AuthorizationError("approval_id must be a valid UUID value")
        existing_approval = await self._repository.get_agent_approval(
            session,
            approval_id=approval_uuid,
            organization_id=org_uuid,
            agent_run_id=run_uuid,
        )
        if existing_approval is None:
            raise AuthorizationError("Approval was not found for this organization and run")
        if existing_approval.status == AgentApprovalStatus.pending.value:
            raise ApprovalRequiredError(approval_id=str(existing_approval.id))
        if existing_approval.status in {
            AgentApprovalStatus.rejected.value,
            AgentApprovalStatus.expired.value,
            AgentApprovalStatus.cancelled.value,
        }:
            raise AuthorizationError("Approval is not active")
        if existing_approval.status != AgentApprovalStatus.approved.value:
            raise AuthorizationError("Approval is not in approved state")
        # R13-05: an approval authorizes the tool it was requested for, never another one;
        # an approval that names no tool (created by hand without one) covers no tool call.
        approved_tool = (existing_approval.request_payload_json or {}).get("tool_name")
        if approved_tool != call.tool_name:
            raise AuthorizationError("Approval does not cover this tool")
        return existing_approval.request_payload_json or {}

    async def _persist_started_tool_call(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        spec: ToolSpec,
        principal: AuthenticatedPrincipal,
        request_id: str | None,
        started_at: datetime,
    ) -> UUID | None:
        if session is None:
            return None
        run_uuid = _parse_uuid(call.run_id)
        org_uuid = _parse_uuid(call.organization_id)
        user_uuid = _parse_uuid(call.user_id)
        if run_uuid is None or org_uuid is None:
            return None
        persisted = await self._repository.create_agent_tool_call(
            session,
            agent_run_id=run_uuid,
            organization_id=org_uuid,
            user_id=user_uuid,
            tool_name=call.tool_name,
            surface=call.surface.value,
            effect_policy=spec.effect_policy.value,
            status=AgentToolCallStatus.running.value,
            call_id=call.call_id,
            idempotency_key=call.idempotency_key,
            arguments=stored_arguments(call.tool_name, call.arguments),
            started_at=started_at,
        )
        await self._audit_tool_event(
            session=session,
            call=call,
            principal=principal,
            request_id=request_id,
            action="agent.tool_call.started",
            metadata={
                "tool_name": call.tool_name,
                "surface": call.surface.value,
                "effect_policy": spec.effect_policy.value,
                "call_id": call.call_id,
            },
        )
        return persisted.id

    async def _persist_finished_tool_call(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        persisted_call_id: UUID | None,
        status: str,
        result: ToolResult,
        completed_at: datetime,
    ) -> None:
        if session is None or persisted_call_id is None:
            return
        org_uuid = _parse_uuid(call.organization_id)
        if org_uuid is None:
            return
        await self._repository.update_agent_tool_call(
            session,
            tool_call_id=persisted_call_id,
            organization_id=org_uuid,
            status=status,
            output=result.output or {},
            error=result.error.model_dump(mode="json") if result.error else {},
            output_size_bytes=len(
                json.dumps(result.output or {}, ensure_ascii=False, default=str).encode("utf-8")
            ),
            latency_ms=result.latency_ms,
            completed_at=completed_at,
        )

    async def _audit_tool_event(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        principal: AuthenticatedPrincipal,
        request_id: str | None,
        action: str,
        metadata: dict[str, Any],
    ) -> None:
        if session is None:
            return
        org_uuid = _parse_uuid(call.organization_id)
        user_uuid = _parse_uuid(call.user_id)
        if org_uuid is None:
            return
        await self._audit_service.record(
            session,
            organization_id=org_uuid,
            user_id=user_uuid,
            action=action,
            resource_type="agent_tool_call",
            resource_id=call.call_id,
            request_id=request_id,
            metadata={
                **metadata,
                "run_id": call.run_id,
                # R13-07: the approval a call ran with, for the audit trail of side effects.
                "approval_id": call.approval_id,
                "principal_user_id": principal.user_id,
                "principal_org_id": principal.organization_id,
            },
            required=False,
        )

    async def _record_tool_usage_event(
        self,
        *,
        session: AsyncSession | None,
        call: ToolCall,
        request_id: str | None,
        success: bool,
        error_code: str | None,
        latency_ms: int | None,
    ) -> None:
        if session is None:
            return
        org_uuid = _parse_uuid(call.organization_id)
        user_uuid = _parse_uuid(call.user_id)
        run_uuid = _parse_uuid(call.run_id)
        if org_uuid is None:
            return
        metadata: dict[str, Any] = {
            "run_id": str(run_uuid) if run_uuid is not None else call.run_id,
            "call_id": call.call_id,
            "tool_name": call.tool_name,
            "surface": call.surface.value,
            "success": success,
            "error_code": error_code,
            "latency_ms": latency_ms,
            "request_id": request_id,
        }
        try:
            await self._usage_repository.create_usage_event(
                session,
                organization_id=org_uuid,
                user_id=user_uuid,
                event_type="agent.tool_call",
                model_name=None,
                input_tokens=0,
                output_tokens=0,
                cost_usd=None,
                metadata=metadata,
            )
        except Exception as exc:
            _logger.warning(
                "agent.tool_call.metric_write_failed",
                tool_name=call.tool_name,
                run_id=call.run_id,
                call_id=call.call_id,
                request_id=request_id,
                error=exc.__class__.__name__,
            )

    async def _record_approval_usage_event(
        self,
        *,
        session: AsyncSession | None,
        organization_id: UUID,
        user_id: UUID | None,
        run_id: UUID,
        approval_id: UUID,
        status: str,
        request_id: str | None,
        tool_name: str | None,
    ) -> None:
        if session is None:
            return
        metadata: dict[str, Any] = {
            "run_id": str(run_id),
            "approval_id": str(approval_id),
            "status": status,
            "tool_name": tool_name,
            "request_id": request_id,
        }
        try:
            await self._usage_repository.create_usage_event(
                session,
                organization_id=organization_id,
                user_id=user_id,
                event_type="agent.approval",
                model_name=None,
                input_tokens=0,
                output_tokens=0,
                cost_usd=None,
                metadata=metadata,
            )
        except Exception as exc:
            _logger.warning(
                "agent.approval.metric_write_failed",
                run_id=str(run_id),
                approval_id=str(approval_id),
                request_id=request_id,
                error=exc.__class__.__name__,
            )

    def _safe_failure_result(
        self,
        *,
        call: ToolCall,
        exc: Exception,
        request_id: str | None,
        latency_ms: int,
    ) -> ToolResult:
        if isinstance(exc, ApprovalRequiredError):
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.approval_required,
                safe_message="Tool execution requires human approval.",
                request_id=request_id,
                retryable=False,
                details={
                    "approval_id": exc.approval_id,
                    "tool_name": call.tool_name,
                },
                latency_ms=latency_ms,
            )
        if isinstance(exc, ContentRefusedError):
            open_check = exc.verdict.unchecked
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.tool_unavailable
                if open_check
                else ToolErrorCode.authorization_failed,
                safe_message=exc.verdict.message,
                request_id=request_id,
                retryable=open_check,
                details={"error": exc.verdict.code, "tool_name": call.tool_name},
                latency_ms=latency_ms,
            )
        if isinstance(exc, ToolDisabledError):
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.tool_unavailable,
                safe_message="Tool is disabled by organization policy.",
                request_id=request_id,
                retryable=False,
                details={"tool_name": call.tool_name},
                latency_ms=latency_ms,
            )
        if isinstance(exc, ToolUnavailableError):
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.tool_unavailable,
                safe_message="Tool is unavailable.",
                request_id=request_id,
                retryable=True,
                details={"tool_name": call.tool_name},
                latency_ms=latency_ms,
            )
        if isinstance(exc, AuthorizationError):
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.authorization_failed,
                safe_message="Tool call is not authorized.",
                request_id=request_id,
                retryable=False,
                details={"error": str(exc)},
                latency_ms=latency_ms,
            )
        if isinstance(exc, TimeoutError):
            return build_safe_tool_error_result(
                call,
                code=ToolErrorCode.tool_unavailable,
                safe_message="Tool execution timed out.",
                request_id=request_id,
                retryable=True,
                details={"error": "timeout"},
                latency_ms=latency_ms,
            )
        message = str(exc)
        if (
            "max_input_bytes" in message
            or "max_output_bytes" in message
            or "budget exceeded" in message
        ):
            code = ToolErrorCode.budget_exceeded
        else:
            code = ToolErrorCode.validation_failed
        return build_safe_tool_error_result(
            call,
            code=code,
            safe_message="Tool call validation failed.",
            request_id=request_id,
            retryable=False,
            details={"error": message},
            latency_ms=latency_ms,
        )
