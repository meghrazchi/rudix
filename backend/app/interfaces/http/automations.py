"""Automations of the signed-in person (AU-05, AU-09)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Header, Response, status

from app.application.automations import drafting, manage, present
from app.domains.automations.repositories import automations as repository
from app.domains.automations.repositories import results
from app.domains.automations.schemas.api import (
    AutomationListResponse,
    AutomationResponse,
    CreateAutomationRequest,
    DraftRequest,
    DraftResponse,
    GalleryResponse,
    PreviewRequest,
    RunResponse,
    SavedAutomationResponse,
    UpdateAutomationRequest,
)
from app.domains.automations.services.switches import organization_switch
from app.interfaces.http.automation_access import (
    FEATURE,
    AskLimit,
    DbSession,
    Now,
    Person,
    parse_id,
    refusals,
)

router = APIRouter(prefix="/automations", tags=["automations"], dependencies=[FEATURE])
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.:-]{8,80}$")]
_WHAT = "automation_not_found"
# "Is this still useful?" is asked after this many results nobody opened.
UNOPENED_RESULTS = 8


@router.get("/gallery", response_model=GalleryResponse)
async def list_gallery(caller: Person, session: DbSession) -> GalleryResponse:
    """Ready-made automations this person can use, with default settings."""
    switch = await organization_switch(session, organization_id=caller.organization_id)
    return GalleryResponse(items=present.gallery(caller), switch=switch or "on")


@router.post("/draft", response_model=DraftResponse)
async def draft_automation(
    payload: DraftRequest, caller: Person, session: DbSession, now: Now, _: AskLimit
) -> DraftResponse:
    """A sentence or a chat question to a filled card. Saves nothing."""
    async with refusals(session):
        return await drafting.draft(session, caller, payload, now=now)


@router.post("/preview", response_model=RunResponse, status_code=status.HTTP_202_ACCEPTED)
async def preview_automation(
    payload: PreviewRequest, caller: Person, session: DbSession, now: Now, _: AskLimit
) -> RunResponse:
    """A real result without turning it on. Follow it with ``GET /automations/runs/{id}``."""
    async with refusals(session):
        return present.run(await manage.preview(session, caller, payload, now=now))


@router.get("/runs/{run_id}", response_model=RunResponse)
async def get_automation_run(run_id: str, caller: Person, session: DbSession) -> RunResponse:
    async with refusals(session):
        run, result_id = await manage.own_run(session, caller, parse_id(run_id, "run_not_found"))
        return present.run(run, result_id)


@router.post("", response_model=SavedAutomationResponse, status_code=status.HTTP_201_CREATED)
async def create_automation(
    payload: CreateAutomationRequest,
    response: Response,
    caller: Person,
    session: DbSession,
    now: Now,
    idempotency_key: IdempotencyKey,
) -> SavedAutomationResponse:
    """Save and turn on. Repeating the request with the same key returns the same one."""
    async with refusals(session):
        row, created = await manage.create(session, caller, payload, key=idempotency_key, now=now)
        if not created:
            response.status_code = status.HTTP_200_OK
        return SavedAutomationResponse(
            **present.automation_values(row), limits=await present.limits(session, caller)
        )


@router.get("", response_model=AutomationListResponse)
async def list_automations(caller: Person, session: DbSession) -> AutomationListResponse:
    """All own automations; their number is small and limited."""
    rows = await repository.list_own(
        session, organization_id=caller.organization_id, owner_id=caller.user_id
    )
    unused = await results.never_opened(
        session,
        organization_id=caller.organization_id,
        automation_ids=[row.id for row in rows if row.status == "active"],
        last=UNOPENED_RESULTS,
    )
    switch = await organization_switch(session, organization_id=caller.organization_id)
    return AutomationListResponse(
        items=[present.automation(row, unused=row.id in unused) for row in rows],
        limits=await present.limits(session, caller),
        switch=switch or "on",
    )


@router.get("/{automation_id}", response_model=AutomationResponse)
async def get_automation(
    automation_id: str, caller: Person, session: DbSession
) -> AutomationResponse:
    async with refusals(session):
        return present.automation(await manage.own(session, caller, parse_id(automation_id, _WHAT)))


@router.patch("/{automation_id}", response_model=AutomationResponse)
async def update_automation(
    automation_id: str,
    payload: UpdateAutomationRequest,
    caller: Person,
    session: DbSession,
    now: Now,
) -> AutomationResponse:
    """New settings start with an empty memory: the next result shows the last seven days."""
    async with refusals(session):
        return present.automation(
            await manage.update(session, caller, parse_id(automation_id, _WHAT), payload, now=now)
        )


@router.delete("/{automation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_automation(automation_id: str, caller: Person, session: DbSession) -> Response:
    """With all of its results."""
    async with refusals(session):
        await manage.remove(session, caller, parse_id(automation_id, _WHAT))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{automation_id}/run", response_model=RunResponse, status_code=status.HTTP_202_ACCEPTED
)
async def run_automation(
    automation_id: str, caller: Person, session: DbSession, now: Now, _: AskLimit
) -> RunResponse:
    async with refusals(session):
        return present.run(
            await manage.run_now(session, caller, parse_id(automation_id, _WHAT), now=now)
        )


@router.post("/{automation_id}/pause", response_model=AutomationResponse)
async def pause_automation(
    automation_id: str, caller: Person, session: DbSession, now: Now
) -> AutomationResponse:
    async with refusals(session):
        return present.automation(
            await manage.pause_own(session, caller, parse_id(automation_id, _WHAT), now=now)
        )


@router.post("/{automation_id}/resume", response_model=AutomationResponse)
async def resume_automation(
    automation_id: str, caller: Person, session: DbSession, now: Now
) -> AutomationResponse:
    async with refusals(session):
        return present.automation(
            await manage.resume(session, caller, parse_id(automation_id, _WHAT), now=now)
        )
