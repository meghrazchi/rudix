"""The threat timeline of an issue (R19-04, D26).

Steps are activity events: the linked evidence, tagged by the detector that matched it, and
the other events of the same run or session in between. Text is not part of an event. When a
viewer with ``ai_security:view_content`` asks for it, it is read from the chat message or the
agent trace for this request only, passed through ``trace_redaction`` under the
organization's trace policy, cut to ``MAX_TEXT``, and the view is audited; without the audit
row there is no answer.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.agents.services.trace_redaction import (
    redact_step_inputs,
    redact_step_outputs,
    redact_tool_call,
)
from app.domains.agents.services.trace_service import AgentTraceService, RetentionPolicySnapshot
from app.domains.ai_security.detectors import registry
from app.domains.ai_security.repositories.issues import IssueRepository
from app.domains.ai_security.repositories.timeline import StepRef, TimelineRepository
from app.domains.ai_security.schemas.activity import as_uuid
from app.domains.ai_security.schemas.issues import (
    TimelineContent,
    TimelineDocument,
    TimelineResponse,
    TimelineRun,
    TimelineStep,
)
from app.domains.ai_security.services.issue_service import IssueService
from app.models.ai_activity import (
    ActivityKind,
    ActivityOutcome,
    ActivitySurface,
    AiActivityEvent,
    AudienceKind,
    DestinationType,
)
from app.models.ai_security import AiSecurityIssue
from app.shared.pagination import encode_cursor, resolve_page_request, split_page, typed_keyset

SORT = "ai_security.timeline.sequence.asc"
MAX_TEXT = 2000
MAX_DOCUMENTS_PER_STEP = 10

_repository = TimelineRepository()
_issues = IssueRepository()
_service = IssueService()
_traces = AgentTraceService()
_audit = AuditLogService()


def _merge(linked: list[StepRef], around: list[StepRef]) -> list[StepRef]:
    return sorted({step[1]: step for step in (*around, *linked)}.values(), key=lambda s: s[0])


async def _titles(
    session: AsyncSession,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    events: Sequence[AiActivityEvent],
) -> dict[UUID, str]:
    """Titles of the documents on this page that the viewer may open."""
    ids = {as_uuid(item) for event in events for item in event.document_ids} - {None}
    found = await _issues.documents(
        session,
        organization_id=organization_id,
        document_ids={item for item in ids if item is not None},
    )
    visible = await filter_authorized_documents(
        session,
        principal=principal,
        organization_id=organization_id,
        documents=found,
        action=Action.view,
        for_people=True,
    )
    return {document.id: document.filename for document in visible}


def _step(
    ref: StepRef, event: AiActivityEvent | None, tag: str | None, titles: dict[UUID, str]
) -> TimelineStep:
    sequence, event_id, occurred_at = ref
    if event is None:
        return TimelineStep(
            event_id=event_id, sequence=sequence, occurred_at=occurred_at, tag=tag, available=False
        )
    documents = [
        TimelineDocument(document_id=document_id, title=titles[document_id])
        for item in event.document_ids
        if (document_id := as_uuid(item)) in titles and document_id is not None
    ]
    return TimelineStep(
        event_id=event_id,
        sequence=sequence,
        occurred_at=occurred_at,
        tag=tag,
        kind=ActivityKind(event.kind),
        surface=ActivitySurface(event.surface),
        outcome=ActivityOutcome(event.outcome),
        tool_name=event.tool_name,
        destination_type=DestinationType(event.destination_type)
        if event.destination_type
        else None,
        audience_kind=AudienceKind(event.audience_kind) if event.audience_kind else None,
        audience_size=event.audience_size,
        document_count=event.document_count,
        sensitive_finding_count=event.sensitive_finding_count,
        documents=documents[:MAX_DOCUMENTS_PER_STEP],
    )


def _call_id(event: AiActivityEvent) -> str | None:
    """The trace row of a tool event, from its key ``tool:{run}:{call}``."""
    kind, _, rest = event.idempotency_key.partition(":")
    return rest.partition(":")[2] or None if kind == "tool" else None


def _clip(value: str | None) -> tuple[str | None, bool]:
    return (value, False) if value is None else (value[:MAX_TEXT], len(value) > MAX_TEXT)


def _content(**texts: str | None) -> TimelineContent:
    clipped = {name: _clip(value) for name, value in texts.items()}
    return TimelineContent(
        **{name: value for name, (value, _) in clipped.items()},
        truncated=any(cut for _, cut in clipped.values()),
    )


def _json(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


async def _contents(
    session: AsyncSession,
    issue: AiSecurityIssue,
    events: Sequence[AiActivityEvent],
    policy: RetentionPolicySnapshot,
) -> dict[UUID, TimelineContent]:
    organization_id = issue.organization_id
    contents: dict[UUID, TimelineContent] = {}
    answers = await _repository.answers(
        session,
        organization_id=organization_id,
        message_ids={event.chat_message_id for event in events if event.chat_message_id},
    )
    for event in events:
        if event.chat_message_id not in answers:
            continue
        question, answer = answers[event.chat_message_id]
        prompt = redact_step_inputs({"question": question}, policy)["question"]
        completion = redact_step_outputs({"completion": answer}, policy)["completion"]
        if event.kind == "prompt":
            contents[event.id] = _content(prompt=prompt)
        elif event.kind in {"generate", "send", "share"}:
            contents[event.id] = _content(answer=completion)
    runs = {event.agent_run_id for event in events if event.agent_run_id}
    for run_id in runs:
        calls = {
            call_id: event
            for event in events
            if event.agent_run_id == run_id and (call_id := _call_id(event))
        }
        traced = await _repository.tool_calls(
            session, organization_id=organization_id, run_id=run_id, call_ids=calls
        )
        for call_id, call in traced.items():
            arguments, output = redact_tool_call(
                call.arguments_json or {}, call.output_json or {}, policy
            )
            contents[calls[call_id].id] = _content(
                tool_arguments=_json(arguments), tool_output=_json(output)
            )
    return contents


async def build_timeline(
    session: AsyncSession,
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
    user_id: UUID,
    issue_id: UUID,
    cursor: str | None,
    limit: int,
    include_content: bool,
    request_id: str | None,
) -> TimelineResponse:
    """One page of steps, oldest first. The caller checked ``view_content`` and commits."""
    issue = await _service.require(session, organization_id=organization_id, issue_id=issue_id)
    page = resolve_page_request(cursor=cursor, offset=0, include_total=False, sort_name=SORT)
    keyset = typed_keyset(page, int)
    after = int(str(keyset[0])) if keyset else 0
    linked = await _repository.linked(session, issue, after=after, limit=limit + 1)
    around = await _repository.surrounding(session, issue, after=after, limit=limit + 1)
    refs, more = split_page(_merge(linked, around), limit)
    events = await _repository.events(session, organization_id=organization_id, steps=refs)
    titles = await _titles(session, principal, organization_id, list(events.values()))

    detector = registry.get(issue.detector)
    evidence = {step[1] for step in linked}
    steps = [
        _step(
            ref,
            events.get(ref[1]),
            detector.step_tag if detector is not None and ref[1] in evidence else None,
            titles,
        )
        for ref in refs
    ]
    if include_content:
        policy = await _traces.get_retention_policy(session, organization_id)
        contents = await _contents(session, issue, list(events.values()), policy)
        for step in steps:
            step.content = contents.get(step.event_id)
        await _audit.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action="ai_security.issue.content_viewed",
            resource_type="ai_security_issue",
            resource_id=issue.id,
            request_id=request_id,
            metadata={"steps_with_content": len(contents), "steps": len(steps)},
            required=True,
        )
    return TimelineResponse(
        steps=steps,
        next_cursor=encode_cursor(SORT, [refs[-1][0]]) if more else None,
        agent_run=await _run(session, issue) if not after else None,
        content_included=include_content,
    )


async def _run(session: AsyncSession, issue: AiSecurityIssue) -> TimelineRun | None:
    if issue.agent_run_id is None:
        return None
    found = await _repository.run_summary(
        session, organization_id=issue.organization_id, run_id=issue.agent_run_id
    )
    if found is None:
        return None
    run, calls = found
    return TimelineRun(
        id=run.id,
        status=run.status,
        surface=run.surface,
        started_at=run.started_at,
        completed_at=run.completed_at,
        tool_call_count=calls,
    )
