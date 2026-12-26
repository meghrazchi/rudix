"""Detection policy administration (R19-03). Callers commit; audit rows join them."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.gate import inline_guard
from app.core.config import settings
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.detectors import registry
from app.domains.ai_security.detectors.base import Detector
from app.domains.ai_security.errors import AiSecurityError, ConflictError, NotFoundError
from app.domains.ai_security.repositories.policies import PolicyRepository
from app.domains.ai_security.schemas.policies import (
    DetectorResponse,
    PolicyCreateRequest,
    PolicyFields,
    PolicyListResponse,
    PolicyResponse,
    PolicyUpdateRequest,
)
from app.models.ai_security import (
    AiSecurityPolicy,
    DetectorKey,
    IssueSeverity,
    PolicyAction,
    PolicyTarget,
)

_RECORDING = (PolicyAction.record, PolicyAction.alert)
# The outbound guard (R19-07) carries these out; without it nothing would, so a policy that
# promises them is not accepted.
_HOLDING = (PolicyAction.require_approval, PolicyAction.block)


def available_actions(detector: Detector[Any], *, guarded: bool) -> tuple[PolicyAction, ...]:
    return _RECORDING + _HOLDING if guarded and detector.enforceable else _RECORDING


async def organization_policies(
    session: AsyncSession, repository: PolicyRepository, organization_id: UUID
) -> list[AiSecurityPolicy]:
    """Every policy of the organization. The migration seeded organizations that existed then
    (disabled); one without built-in policies is new and gets them enabled, in record mode."""
    limit = settings.ai_security_max_policies
    rows = await repository.list_all(session, organization_id=organization_id, limit=limit)
    if any(row.is_builtin for row in rows):
        return rows
    await repository.ensure_builtin(
        session, organization_id=organization_id, detectors=registry.available()
    )
    return await repository.list_all(session, organization_id=organization_id, limit=limit)


def _detector_response(key: DetectorKey, *, guarded: bool) -> DetectorResponse:
    detector = registry.get(key)
    if detector is None:
        return DetectorResponse(key=key, available=False)
    return DetectorResponse(
        key=key,
        available=True,
        threat_type=detector.threat_type,
        default_severity=detector.default_severity,
        default_thresholds=registry.parse_thresholds(detector, {}).model_dump(mode="json"),
        threshold_schema=detector.thresholds.model_json_schema(),
        actions=list(available_actions(detector, guarded=guarded)),
    )


def policy_response(policy: AiSecurityPolicy, detector: Detector[Any]) -> PolicyResponse:
    return PolicyResponse(
        id=policy.id,
        name=policy.name,
        detector=detector.key,
        threat_type=detector.threat_type,
        is_builtin=policy.is_builtin,
        enabled=policy.enabled,
        severity=IssueSeverity(policy.severity),
        thresholds=registry.parse_thresholds(detector, policy.thresholds).model_dump(mode="json"),
        applies_to=PolicyTarget(policy.applies_to),
        action=PolicyAction(policy.action),
        version=policy.version,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )


def _available(key: str) -> Detector[Any]:
    detector = registry.get(key)
    if detector is None:
        raise AiSecurityError("detector_unavailable", "This detector is not available yet")
    return detector


async def _check_action(
    session: AsyncSession, organization_id: UUID, detector: Detector[Any], action: PolicyAction
) -> None:
    if action in _RECORDING:
        return
    guarded = await inline_guard.enabled(session, organization_id)
    if action not in available_actions(detector, guarded=guarded):
        reason = (
            "This detector can only record or alert"
            if guarded
            else "Approvals and blocking need the inline guard, which is off for this organization"
        )
        raise AiSecurityError("action_unavailable", reason)


def _checked_thresholds(detector: Detector[Any], payload: PolicyFields) -> dict[str, Any]:
    """Only the keys the caller set, in canonical form; the rest follow the defaults."""
    if payload.applies_to is PolicyTarget.listed:
        raise AiSecurityError(
            "agents_not_listable", "Policies for listed agents need agents, which do not exist yet"
        )
    try:
        parsed = detector.thresholds.model_validate(payload.thresholds)
    except ValidationError as exc:
        # Field names and limits only; the rejected value is not repeated.
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors(include_input=False, include_url=False)[:5]
        )
        raise AiSecurityError("invalid_thresholds", f"Invalid thresholds: {details}") from exc
    return parsed.model_dump(mode="json", exclude_unset=True)


class PolicyService:
    def __init__(
        self, repository: PolicyRepository | None = None, audit: AuditLogService | None = None
    ) -> None:
        self._repository = repository or PolicyRepository()
        self._audit = audit or AuditLogService()

    async def list_policies(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> PolicyListResponse:
        rows = await organization_policies(session, self._repository, organization_id)
        guarded = await inline_guard.enabled(session, organization_id)
        return PolicyListResponse(
            items=[
                policy_response(row, detector)
                for row in rows
                if (detector := registry.get(row.detector)) is not None
            ],
            detectors=[_detector_response(key, guarded=guarded) for key in DetectorKey],
            inline_guard_enabled=guarded,
        )

    async def create_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        payload: PolicyCreateRequest,
        request_id: str | None,
    ) -> PolicyResponse:
        detector = _available(payload.detector)
        thresholds = _checked_thresholds(detector, payload)
        await _check_action(session, organization_id, detector, payload.action)
        count = await self._repository.count(session, organization_id=organization_id)
        if count >= settings.ai_security_max_policies:
            raise ConflictError("policy_limit", "The policy limit is reached")
        policy = AiSecurityPolicy(
            organization_id=organization_id,
            detector=detector.key.value,
            is_builtin=False,
            version=1,
            created_by_id=user_id,
        )
        await self._write(session, policy, payload, thresholds, user_id)
        await self._record(session, policy, user_id, "created", request_id)
        return policy_response(policy, detector)

    async def update_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        policy_id: UUID,
        payload: PolicyUpdateRequest,
        request_id: str | None,
    ) -> PolicyResponse:
        policy = await self._repository.get_for_update(
            session, organization_id=organization_id, policy_id=policy_id
        )
        if policy is None:
            raise NotFoundError("policy_not_found", "Policy not found")
        detector = _available(policy.detector)
        thresholds = _checked_thresholds(detector, payload)
        # An action that stays as it is may be kept, so the policy can still be switched off.
        if payload.action != policy.action:
            await _check_action(session, organization_id, detector, payload.action)
        if payload.version != policy.version:
            raise ConflictError("policy_changed", "The policy was changed; load it again")
        policy.version += 1
        await self._write(session, policy, payload, thresholds, user_id)
        await self._record(session, policy, user_id, "updated", request_id)
        return policy_response(policy, detector)

    async def _write(
        self,
        session: AsyncSession,
        policy: AiSecurityPolicy,
        payload: PolicyFields,
        thresholds: dict[str, Any],
        user_id: UUID,
    ) -> None:
        try:
            async with session.begin_nested():
                policy.name = payload.name
                policy.enabled = payload.enabled
                policy.severity = payload.severity.value
                policy.thresholds = thresholds
                policy.applies_to = payload.applies_to.value
                policy.action = payload.action.value
                policy.updated_by_id = user_id
                session.add(policy)
        except IntegrityError as exc:
            raise ConflictError("policy_exists", "A policy with this name exists") from exc
        await session.refresh(policy)

    async def _record(
        self,
        session: AsyncSession,
        policy: AiSecurityPolicy,
        user_id: UUID,
        verb: str,
        request_id: str | None,
    ) -> None:
        await self._audit.record(
            session,
            organization_id=policy.organization_id,
            user_id=user_id,
            action=f"ai_security.policy.{verb}",
            resource_type="ai_security_policy",
            resource_id=policy.id,
            request_id=request_id,
            metadata={
                "detector": policy.detector,
                "enabled": policy.enabled,
                "severity": policy.severity,
                "action": policy.action,
                "applies_to": policy.applies_to,
                "thresholds": policy.thresholds,
                "version": policy.version,
            },
        )
