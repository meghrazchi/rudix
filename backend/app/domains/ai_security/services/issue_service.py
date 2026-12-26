"""Issue list, detail, and triage (R19-04). Callers commit; audit rows join them."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.ai_security.errors import AiSecurityError, ConflictError, NotFoundError
from app.domains.ai_security.repositories.issues import (
    ISSUE_SORT,
    IssueFilters,
    IssueRepository,
)
from app.domains.ai_security.schemas.activity import as_uuid
from app.domains.ai_security.schemas.issues import (
    IssueDetail,
    IssueListResponse,
    IssueNote,
    IssueNoteRequest,
    IssueResource,
    IssueSummary,
    IssueUpdateRequest,
    PersonRef,
)
from app.domains.ai_security.services.pseudonyms import actor_label
from app.models.ai_security import (
    UNRESOLVED_STATUSES,
    AiSecurityIssue,
    AiSecurityIssueNote,
    DetectorKey,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    ThreatType,
)
from app.shared.pagination import encode_cursor, resolve_page_request, split_page, typed_keyset

MAX_NOTES = 200
_RESOURCE = "ai_security_issue"


def _person(user_id: UUID | None, names: dict[UUID, str | None]) -> PersonRef | None:
    if user_id is None or user_id not in names:
        return None
    return PersonRef(user_id=user_id, display_name=names[user_id])


def _summary(issue: AiSecurityIssue, names: dict[UUID, str | None]) -> IssueSummary:
    return IssueSummary(
        id=issue.id,
        title=issue.title,
        detector=DetectorKey(issue.detector),
        threat_type=ThreatType(issue.threat_type),
        source=IssueSource(issue.source),
        severity=IssueSeverity(issue.severity),
        status=IssueStatus(issue.status),
        policy_id=issue.policy_id,
        policy_version=issue.policy_version,
        actor_label=actor_label(issue.organization_id, issue.actor_user_id),
        assignee=_person(issue.assignee_user_id, names),
        first_seen_at=issue.first_seen_at,
        last_seen_at=issue.last_seen_at,
        event_count=issue.event_count,
        resource_count=issue.resource_count,
        out_of_scope_resource_count=issue.out_of_scope_resource_count,
    )


class IssueService:
    def __init__(
        self, repository: IssueRepository | None = None, audit: AuditLogService | None = None
    ) -> None:
        self._repository = repository or IssueRepository()
        self._audit = audit or AuditLogService()

    async def list_issues(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        filters: IssueFilters,
        cursor: str | None,
        limit: int,
    ) -> IssueListResponse:
        page = resolve_page_request(
            cursor=cursor, offset=0, include_total=False, sort_name=ISSUE_SORT
        )
        rows = await self._repository.list_page(
            session,
            organization_id=organization_id,
            filters=filters,
            keyset=typed_keyset(page, datetime, UUID),
            limit=limit + 1,
        )
        items, more = split_page(rows, limit)
        names = await self._repository.names(
            session,
            organization_id=organization_id,
            user_ids={item.assignee_user_id for item in items if item.assignee_user_id},
        )
        last = items[-1] if more else None
        return IssueListResponse(
            items=[_summary(item, names) for item in items],
            next_cursor=encode_cursor(ISSUE_SORT, [last.last_seen_at, last.id]) if last else None,
        )

    async def require(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        issue_id: UUID,
        for_update: bool = False,
    ) -> AiSecurityIssue:
        issue = await self._repository.get(
            session, organization_id=organization_id, issue_id=issue_id, for_update=for_update
        )
        if issue is None:
            raise NotFoundError("issue_not_found", "Issue not found")
        return issue

    async def open_issue(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        issue_id: UUID,
        request_id: str | None,
    ) -> IssueDetail:
        """The detail with the actor's name. Without the audit row there is no answer."""
        issue = await self.require(session, organization_id=organization_id, issue_id=issue_id)
        return await self._revealed(session, principal, issue, user_id, request_id)

    async def _revealed(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        issue: AiSecurityIssue,
        user_id: UUID,
        request_id: str | None,
    ) -> IssueDetail:
        """Every response that names the actor or the run goes through here."""
        detail = await self._detail(session, principal, issue)
        await self._record(
            session,
            issue,
            user_id,
            "viewed",
            request_id,
            {"actor_revealed": detail.actor is not None},
            required=True,
        )
        return detail

    async def update_issue(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        issue_id: UUID,
        payload: IssueUpdateRequest,
        request_id: str | None,
    ) -> IssueDetail:
        issue = await self.require(
            session, organization_id=organization_id, issue_id=issue_id, for_update=True
        )
        sent = payload.model_fields_set
        assignee = payload.assignee_user_id
        if assignee is not None and not await self._repository.is_member(
            session, organization_id=organization_id, user_id=assignee
        ):
            raise AiSecurityError("assignee_not_found", "The assignee is not an active member")
        before = {
            "status": issue.status,
            "severity": issue.severity,
            "assignee_user_id": issue.assignee_user_id,
        }
        try:
            async with session.begin_nested():
                if payload.status is not None:
                    self._set_status(issue, payload.status.value)
                if payload.severity is not None:
                    issue.severity = payload.severity.value
                    issue.severity_is_manual = True
                if "assignee_user_id" in sent:
                    issue.assignee_user_id = assignee
                if "resolution_note" in sent:
                    issue.resolution_note = payload.resolution_note
        except IntegrityError as exc:
            raise ConflictError(
                "issue_superseded", "A newer unresolved issue exists for the same activity"
            ) from exc
        await session.refresh(issue)
        after = {name: getattr(issue, name) for name in before}
        changes = {
            name: {"from": str(before[name]), "to": str(after[name])}
            for name in before
            if before[name] != after[name]
        }
        # The note is a person's text about the case; the audit row only says it changed.
        await self._record(
            session,
            issue,
            user_id,
            "updated",
            request_id,
            {"changes": changes, "resolution_note_changed": "resolution_note" in sent},
        )
        return await self._revealed(session, principal, issue, user_id, request_id)

    @staticmethod
    def _set_status(issue: AiSecurityIssue, status: str) -> None:
        closed = status not in {item.value for item in UNRESOLVED_STATUSES}
        if status != issue.status:
            issue.resolved_at = datetime.now(UTC) if closed else None
        issue.status = status

    async def add_note(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        issue_id: UUID,
        payload: IssueNoteRequest,
        request_id: str | None,
    ) -> IssueNote:
        # The row lock makes the limit hold under concurrent notes.
        issue = await self.require(
            session, organization_id=organization_id, issue_id=issue_id, for_update=True
        )
        if await self._repository.note_count(session, issue) >= MAX_NOTES:
            raise ConflictError("note_limit", "The note limit of this issue is reached")
        note = AiSecurityIssueNote(
            organization_id=organization_id,
            issue_id=issue.id,
            author_user_id=user_id,
            body=payload.body,
        )
        session.add(note)
        await session.flush()
        await session.refresh(note)
        await self._record(
            session, issue, user_id, "note_added", request_id, {"note_id": str(note.id)}
        )
        names = await self._repository.names(
            session, organization_id=organization_id, user_ids={user_id}
        )
        return self._note(note, names)

    @staticmethod
    def _note(note: AiSecurityIssueNote, names: dict[UUID, str | None]) -> IssueNote:
        return IssueNote(
            id=note.id,
            author=_person(note.author_user_id, names),
            body=note.body,
            created_at=note.created_at,
        )

    async def _detail(
        self, session: AsyncSession, principal: AuthenticatedPrincipal, issue: AiSecurityIssue
    ) -> IssueDetail:
        notes = await self._repository.notes(session, issue, limit=MAX_NOTES)
        people = {issue.actor_user_id, issue.assignee_user_id, *(n.author_user_id for n in notes)}
        names = await self._repository.names(
            session,
            organization_id=issue.organization_id,
            user_ids={person for person in people if person is not None},
        )
        outside = {as_uuid(item) for item in issue.out_of_scope_resource_ids}
        ids = {as_uuid(item) for item in issue.resource_ids} | outside
        found = await self._repository.documents(
            session,
            organization_id=issue.organization_id,
            document_ids={item for item in ids if item is not None},
        )
        visible = await filter_authorized_documents(
            session,
            principal=principal,
            organization_id=issue.organization_id,
            documents=found,
            action=Action.view,
            for_people=True,
        )
        return IssueDetail(
            **_summary(issue, names).model_dump(),
            actor=_person(issue.actor_user_id, names),
            agent_run_id=issue.agent_run_id,
            chat_session_id=issue.chat_session_id,
            resolution_note=issue.resolution_note,
            resolved_at=issue.resolved_at,
            created_at=issue.created_at,
            updated_at=issue.updated_at,
            resources=[
                IssueResource(
                    document_id=item.id, title=item.filename, out_of_scope=item.id in outside
                )
                for item in visible
            ],
            hidden_resource_count=max(issue.resource_count - len(visible), 0),
            notes=[self._note(note, names) for note in notes],
        )

    async def _record(
        self,
        session: AsyncSession,
        issue: AiSecurityIssue,
        user_id: UUID,
        verb: str,
        request_id: str | None,
        metadata: dict[str, Any],
        *,
        required: bool = False,
    ) -> None:
        await self._audit.record(
            session,
            organization_id=issue.organization_id,
            user_id=user_id,
            action=f"ai_security.issue.{verb}",
            resource_type=_RESOURCE,
            resource_id=issue.id,
            request_id=request_id,
            metadata=metadata,
            required=required,
        )
