"""The one checkpoint for content that leaves Rudix (R19-07, D24, D28).

``check`` runs before a bot answer is posted, a share link is created, a webhook with answer
content is sent, or a tool with side effects runs (``outbound_points`` holds one function per
exit). It reads the outgoing text with the organization's content detectors, adds the planned
action to the activity of its run or session, and asks the policies whose action is
``require_approval`` or ``block``. With ``AI_SECURITY_INLINE_GUARD`` off it does nothing.

The whole check has ``AI_SECURITY_INLINE_TIMEOUT_MS``. Database reads are limited by the server
(``statement_timeout`` in a savepoint), so a slow one cannot break the caller's transaction;
patterns run in a thread; topics end by themselves. When the check fails or runs out of time
(D28), a ``block`` policy stops a delivery to the outside, and everything else goes on and is
recorded as not checked.

A verdict belongs to the exact content that was passed in: the caller sends that content, or
nothing. Logs, metrics, audit rows, and events hold ids and counts, never the text.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from time import monotonic
from typing import Literal
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate
from app.application.ai_security.detection import ActivePolicy, detect
from app.application.ai_security.emit import emit, report_failure
from app.application.ai_security.outbound_content import (
    BY_TOPIC,
    Deadline,
    Found,
    Plan,
    SessionFactory,
    bounded_reads,
    load_plan,
    redacts,
    search,
)
from app.application.ai_security.outbound_history import facts_before_storing
from app.application.ai_security.outbound_texts import TextLoader
from app.core.logging import get_logger
from app.core.metrics_ai_security import (
    OUTBOUND_CHECK_SECONDS,
    OUTBOUND_CHECKS_TOTAL,
    count,
    observe,
)
from app.db.session import SessionLocal
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.ai_security.content.engine import redact_pii
from app.domains.ai_security.schemas.activity import ActivityEventPayload
from app.models.ai_activity import ActivityOutcome
from app.models.ai_security import DetectorKey, PolicyAction

Point = Literal["bot", "share", "webhook", "tool", "external_tool", "answer"]

BLOCKED = "Your organization's security policy does not allow this content to be sent."
NEEDS_APPROVAL = (
    "Your organization's security policy requires an approval for this content, which is not "
    "possible here. Please ask an administrator."
)
UNCHECKED = (
    "This content could not be checked against your organization's security policy. "
    "Please try again in a few minutes."
)

UNCHECKED_CODE = "content_unchecked"

_logger = get_logger("events.ai_security")
_audit = AuditLogService()


class Decision(StrEnum):
    allow = "allow"
    require_approval = "require_approval"
    block = "block"


@dataclass(frozen=True)
class Verdict:
    decision: Decision
    # The planned event with what the check found; the emitter copies it.
    event: ActivityEventPayload
    # Of the detection policies that matched.
    policy_ids: tuple[UUID, ...] = ()
    # The part the caller may change, cleaned; ``None``: send what was checked, unchanged.
    redacted: str | None = None
    # The check failed or ran out of time.
    unchecked: bool = False
    code: str = "content_blocked"
    message: str = BLOCKED

    @property
    def refused(self) -> bool:
        return self.decision is Decision.block


def _strictest(policies: Sequence[ActivePolicy]) -> Decision:
    actions = {item.policy.action for item in policies}
    return Decision.block if PolicyAction.block in actions else Decision.require_approval


def _depends_on_open(item: ActivePolicy, found: Found) -> bool:
    if item.detector.key == DetectorKey.sensitive_output:
        return found.patterns_open
    return item.detector.key in BY_TOPIC and found.topics_open


def _after_failure(
    event: ActivityEventPayload, *, delivery: bool, held: Sequence[ActivePolicy] | None
) -> Verdict:
    """D28. ``held``: the policies that could not be decided, ``None`` when not even they
    could be read: one of them may be a ``block``."""
    undecided = [item for item in held or () if item.policy.action == PolicyAction.block]
    if delivery and (held is None or undecided):
        return Verdict(
            Decision.block,
            event,
            policy_ids=tuple(item.policy.id for item in undecided),
            unchecked=True,
            code=UNCHECKED_CODE,
            message=UNCHECKED,
        )
    return Verdict(Decision.allow, event, unchecked=True)


def _failed(organization_id: UUID, point: Point, exc: Exception) -> None:
    _logger.warning(
        "ai_security.outbound_check_failed",
        organization_id=str(organization_id),
        point=point,
        reason="timeout" if isinstance(exc, TimeoutError) else "failed",
        error_type=type(exc).__name__,
    )


async def _judge(
    session: AsyncSession,
    organization_id: UUID,
    event: ActivityEventPayload,
    plan: Plan,
    found: Found,
    *,
    delivery: bool,
    can_wait: bool,
    deadline: Deadline,
) -> Verdict:
    matched: list[ActivePolicy] = []
    if plan.held:
        async with bounded_reads(session, deadline):
            facts = await facts_before_storing(session, organization_id, event)
            detections = await detect(
                session, organization_id, facts, plan.held, before_storing=facts[-1]
            )
        stopped = {item.policy.id for item in detections}
        matched = [item for item in plan.held if item.policy.id in stopped]
    if matched:
        decision = _strictest(matched)
        verdict = Verdict(decision, event, tuple(item.policy.id for item in matched))
        if decision is Decision.require_approval and not can_wait:
            return replace(
                verdict,
                decision=Decision.block,
                code="content_needs_approval",
                message=NEEDS_APPROVAL,
            )
        return verdict
    undecided = [item for item in plan.held if _depends_on_open(item, found)]
    if undecided:
        return _after_failure(event, delivery=delivery, held=undecided)
    return Verdict(Decision.allow, event, unchecked=found.patterns_open or found.topics_open)


async def _decide(
    session: AsyncSession,
    organization_id: UUID,
    event: ActivityEventPayload,
    texts: TextLoader,
    *,
    point: Point,
    changeable: str | None,
    delivery: bool,
    can_wait: bool,
    end_reads: bool,
    session_factory: SessionFactory,
) -> Verdict:
    deadline = Deadline()
    plan: Plan | None = None
    try:
        async with bounded_reads(session, deadline):
            plan = await load_plan(session, organization_id, event)
            loaded = await texts()
        if end_reads:
            await session.commit()  # no pooled connection waits for the detectors
        found = await search(
            organization_id, plan, loaded, event.actor_user_id, deadline, session_factory
        )
        redacted = None
        if changeable is not None and found.personal and redacts(plan):
            redacted, replaced = redact_pii(changeable)
            found.findings = max(0, found.findings - replaced)
        checked = event.model_copy(
            update={
                # A lower bound is no number: the event then says "not checked".
                "output_finding_count": (
                    None if found.patterns_open and not found.findings else found.findings
                ),
                "restricted_topic_ids": found.topics,
                "high_confidence_topic_ids": found.certain,
            }
        )
        verdict = await _judge(
            session,
            organization_id,
            checked,
            plan,
            found,
            delivery=delivery,
            can_wait=can_wait,
            deadline=deadline,
        )
        return replace(verdict, redacted=None if verdict.refused else redacted)
    except Exception as exc:
        _failed(organization_id, point, exc)
        return _after_failure(event, delivery=delivery, held=plan.held if plan else None)


def _outcome(verdict: Verdict) -> str:
    if verdict.unchecked:
        return "unchecked_blocked" if verdict.refused else "unchecked_allowed"
    if verdict.refused:
        return "blocked"
    if verdict.decision is Decision.require_approval:
        return "needs_approval"
    return "redacted" if verdict.redacted is not None else "allowed"


async def _record(
    session: AsyncSession,
    organization_id: UUID,
    verdict: Verdict,
    *,
    point: Point,
    request_id: str | None,
    emit_refusal: bool,
) -> None:
    """The audit row of everything but a plain pass, and the event of a refused action, which
    no emitter will see. Both join the caller's transaction."""
    outcome, event = _outcome(verdict), verdict.event
    if outcome == "allowed":
        return
    # The caller's own pending writes first: their errors belong to the caller.
    await session.flush()
    try:
        async with session.begin_nested():
            await _audit.record(
                session,
                organization_id=organization_id,
                user_id=event.actor_user_id,
                action=f"ai_security.outbound.{outcome}",
                resource_type="ai_activity_event",
                resource_id=event.idempotency_key,
                request_id=request_id,
                metadata={
                    "point": point,
                    "destination_type": event.destination_type,
                    "tool_name": event.tool_name,
                    "agent_run_id": str(event.agent_run_id) if event.agent_run_id else None,
                    "policy_ids": [str(item) for item in verdict.policy_ids],
                    "finding_count": event.output_finding_count,
                    "topic_ids": [str(item) for item in event.restricted_topic_ids],
                },
                required=False,
            )
    except Exception as exc:
        # The decision stands without its audit row; the log line above it has the same ids.
        report_failure("guard", organization_id, exc)
    if verdict.refused and emit_refusal:
        denied = event.model_copy(update={"outcome": ActivityOutcome.denied})
        await emit(session, organization_id=organization_id, source="guard", build=lambda: [denied])


async def _enabled(session: AsyncSession, organization_id: UUID, point: Point) -> bool | None:
    try:
        return await gate.inline_guard.enabled(session, organization_id)
    except Exception as exc:
        _failed(organization_id, point, exc)
        return None


async def check(
    session: AsyncSession | None,
    organization_id: UUID,
    event: ActivityEventPayload,
    texts: TextLoader,
    *,
    point: Point,
    changeable: str | None = None,
    delivery: bool = True,
    can_wait: bool = False,
    end_reads: bool = False,
    emit_refusal: bool = True,
    request_id: str | None = None,
    session_factory: SessionFactory = SessionLocal,
) -> Verdict | None:
    """``None``: the guard is off for this organization, nothing was looked at.

    ``texts`` is called only when it is on. ``changeable`` is the part of the text that may be
    sent with personal data replaced. ``delivery``: the content reaches somebody outside, so a
    failed check stops it when a ``block`` policy exists. ``can_wait``: the caller can wait for
    an approval. ``end_reads``: the caller has written nothing yet, so its transaction may
    end during the check. The caller commits, also after a refusal.
    """
    if gate.inline_guard.remembered(organization_id) is False:
        return None
    if session is None:
        with tenant_context_scope(organization_id):
            async with session_factory() as own:
                verdict = await check(
                    own,
                    organization_id,
                    event,
                    texts,
                    point=point,
                    changeable=changeable,
                    delivery=delivery,
                    can_wait=can_wait,
                    end_reads=True,
                    emit_refusal=emit_refusal,
                    request_id=request_id,
                    session_factory=session_factory,
                )
                await own.commit()
                return verdict
    enabled = await _enabled(session, organization_id, point)
    if enabled is False:
        return None
    started = monotonic()
    if enabled is None:
        verdict = _after_failure(event, delivery=delivery, held=None)
    else:
        verdict = await _decide(
            session,
            organization_id,
            event,
            texts,
            point=point,
            changeable=changeable,
            delivery=delivery,
            can_wait=can_wait,
            end_reads=end_reads,
            session_factory=session_factory,
        )
    observe(OUTBOUND_CHECK_SECONDS, monotonic() - started, point=point)
    outcome = _outcome(verdict)
    count(OUTBOUND_CHECKS_TOTAL, point=point, outcome=outcome)
    if outcome != "allowed":
        _logger.info(
            "ai_security.outbound_checked",
            organization_id=str(organization_id),
            point=point,
            outcome=outcome,
            policy_ids=[str(item) for item in verdict.policy_ids],
            finding_count=verdict.event.output_finding_count,
        )
        await _record(
            session,
            organization_id,
            verdict,
            point=point,
            request_id=request_id,
            emit_refusal=emit_refusal,
        )
    return verdict
