"""Rows for automation tests: a small organization, documents, and automations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.services.version_service import create_document_version
from app.models.automation import Automation, AutomationRun
from app.models.automation_result import (
    AutomationResult,
    AutomationResultPart,
    AutomationResultSource,
)
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentVersionChangeReason
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User

NOW = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


@dataclass
class World:
    session: AsyncSession
    organization_id: UUID
    users: dict[str, User] = field(default_factory=dict)

    def user_id(self, role: str) -> UUID:
        return self.users[role].id


async def add_user(world: World, role: str, *, name: str | None = None) -> User:
    user = User(
        organization_id=world.organization_id,
        external_auth_id=f"automation-{uuid4()}",
        email=f"{role}-{uuid4().hex[:8]}@example.test",
    )
    world.session.add(user)
    await world.session.flush()
    world.session.add(
        OrganizationMember(organization_id=world.organization_id, user_id=user.id, role=role)
    )
    await world.session.flush()
    world.users[name or role] = user
    return user


async def make_world(session: AsyncSession, *roles: str) -> World:
    organization = Organization(name="Automations", slug=f"automations-{uuid4().hex[:10]}")
    session.add(organization)
    await session.flush()
    world = World(session=session, organization_id=organization.id)
    for role in roles or ("owner", "member"):
        await add_user(world, role)
    await session.commit()
    return world


async def add_document(
    world: World,
    name: str = "policy.pdf",
    *,
    text: str = "The travel policy needs approval above 500 EUR.",
    indexed_at: datetime | None = NOW - timedelta(days=30),
    status: str = "indexed",
    uploader: str | None = None,
    **values: Any,
) -> Document:
    """One indexed document with one version and one chunk."""
    owner = world.users[uploader] if uploader else next(iter(world.users.values()))
    document = Document(
        organization_id=world.organization_id,
        uploaded_by_user_id=owner.id,
        filename=name,
        file_type="pdf",
        status=status,
        checksum=uuid4().hex * 2,
        ingestion_source="upload",
        created_at=(indexed_at or NOW) - timedelta(minutes=5),
        **values,
    )
    world.session.add(document)
    await world.session.flush()
    version = await create_document_version(
        world.session, document=document, change_reason=DocumentVersionChangeReason.initial_upload
    )
    version.indexed_at = indexed_at
    world.session.add(
        DocumentChunk(
            organization_id=world.organization_id,
            document_id=document.id,
            chunk_index=0,
            text=text,
            page_number=1,
            index_version="v1",
            embedding_model="fake-embedding",
        )
    )
    await world.session.commit()
    return document


async def change_document(world: World, document: Document, *, indexed_at: datetime) -> None:
    document.checksum = uuid4().hex * 2
    version = await create_document_version(
        world.session, document=document, change_reason=DocumentVersionChangeReason.content_update
    )
    version.indexed_at = indexed_at
    await world.session.commit()


async def add_automation(world: World, *, owner: str = "member", **values: Any) -> Automation:
    row = Automation(
        **{
            "organization_id": world.organization_id,
            "owner_id": world.user_id(owner),
            "name": "What changed",
            "recipe_key": "dates_ahead",
            "settings": {},
            "trigger_type": "schedule",
            "schedule": {"kind": "weekly", "weekday": "monday", "time": "08:00"},
            "cron": "0 8 * * 1",
            "timezone": "UTC",
            "status": "active",
            "next_run_at": NOW - timedelta(minutes=1),
        }
        | values
    )
    world.session.add(row)
    await world.session.commit()
    return row


async def add_run(world: World, automation: Automation, **values: Any) -> AutomationRun:
    row = AutomationRun(
        **{
            "organization_id": world.organization_id,
            "automation_id": automation.id,
            "tick_key": uuid4().hex,
            "kind": "schedule",
            "status": "queued",
            "planned_for": NOW,
        }
        | values
    )
    world.session.add(row)
    await world.session.commit()
    return row


async def add_result(
    world: World,
    automation: Automation,
    *,
    parts: list[tuple[dict[str, Any], list[Document]]] | None = None,
    **values: Any,
) -> AutomationResult:
    """A finished run with its result; ``parts`` are (content, source documents)."""
    run = await add_run(world, automation, status="finished", outcome_code="news")
    result = AutomationResult(
        **{
            "organization_id": world.organization_id,
            "automation_id": automation.id,
            "run_id": run.id,
            "owner_id": automation.owner_id,
            "kind": "news",
            "expires_at": NOW + timedelta(days=90),
        }
        | values
    )
    world.session.add(result)
    await world.session.flush()
    for position, (content, documents) in enumerate(parts or []):
        part = AutomationResultPart(
            organization_id=world.organization_id,
            result_id=result.id,
            position=position,
            type="text",
            content=content,
            source_count=len(documents),
        )
        world.session.add(part)
        await world.session.flush()
        for document in documents:
            world.session.add(
                AutomationResultSource(
                    organization_id=world.organization_id,
                    part_id=part.id,
                    document_id=document.id,
                    cited=True,
                )
            )
    await world.session.commit()
    return result


def same_session(session: AsyncSession) -> Callable[[], Any]:
    """A session factory that hands out the test's own session and leaves it open."""

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield session

    return factory
