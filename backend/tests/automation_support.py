"""Rows for automation tests: a small organization, documents, and automations."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.automations import executing
from app.application.automations.saving import _save_seen
from app.core.config import settings
from app.domains.automations.recipes import registry
from app.domains.automations.recipes.base import (
    Answer,
    ModelTools,
    Outcome,
    Part,
    Passage,
    Recipe,
    RecipeSettings,
    RunContext,
    SourceRef,
)
from app.domains.automations.schemas.choices import Place, Schedule
from app.domains.automations.services.owner import load_owner
from app.domains.automations.services.times import aware
from app.domains.documents.services.version_service import create_document_version
from app.models.authorization import ResourceAccessDeny
from app.models.automation import Automation, AutomationRun
from app.models.automation_result import (
    AutomationPartType,
    AutomationResult,
    AutomationResultPart,
    AutomationResultSource,
)
from app.models.connector import ConnectorConnection, ConnectorProvider, ExternalItem
from app.models.connector_source import SourceDocument
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentVersionChangeReason
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.outbox import OutboxMessage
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
    organization = Organization(
        name=f"Automations {uuid4().hex[:10]}", slug=f"automations-{uuid4().hex[:10]}"
    )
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
            token_count=12,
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
    """A session factory on the connection of the test's session: own identity map and
    rollback as in a worker, and everything is gone after the test."""

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        async with AsyncSession(
            bind=session.bind,
            expire_on_commit=False,
            autoflush=False,
            join_transaction_mode="create_savepoint",
        ) as own:
            yield own

    return factory


class Broker:
    """Stands in for the message broker: keeps what the outbox published."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, dispatch: Any) -> str:
        self.sent.append((dispatch.task_name, dict(dispatch.kwargs)))
        return "sent"

    def names(self) -> list[str]:
        return [name for name, _ in self.sent]


class FakeRecipe:
    """A recipe whose outcome, error, or side effect the test chooses."""

    def __init__(self) -> None:
        self.outcome = Outcome(news=False)
        self.error: BaseException | None = None
        self.before: Callable[[RunContext], Any] | None = None
        self.contexts: list[RunContext] = []

    async def run(self, ctx: RunContext) -> Outcome:
        self.contexts.append(ctx)
        if self.before is not None:
            await self.before(ctx)
        if self.error is not None:
            raise self.error
        return self.outcome

    def as_recipe(self, key: str = "fake", **values: Any) -> Recipe:
        return Recipe(
            **{
                "key": key,
                "version": 1,
                "settings_model": RecipeSettings,
                "schedules": ("weekly",),
                "default_schedule": Schedule(kind="weekly", weekday="monday"),
                "run": self.run,
                "wake_on": frozenset({"documents"}),
            }
            | values
        )


def text_part(*documents: Document, text: str = "Found") -> Part:
    return Part(
        type=AutomationPartType.text,
        content={"role": "answer", "text": text, "citations": []},
        sources=tuple(SourceRef(document.id) for document in documents),
    )


async def outbox_rows(session: AsyncSession, task_name: str) -> list[OutboxMessage]:
    rows = await session.execute(
        select(OutboxMessage)
        .where(OutboxMessage.task_name == task_name)
        .order_by(OutboxMessage.created_at)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def fresh(session: AsyncSession, row: Any) -> Any:
    """The row as it is in the database now."""
    return await session.get(type(row), row.id, populate_existing=True)


@pytest.fixture
def broker(monkeypatch: pytest.MonkeyPatch) -> Broker:
    """Turns the feature on, stops the clock at ``NOW``, and catches messages."""
    caught = Broker()
    monkeypatch.setattr(outbox, "_publish", caught)
    monkeypatch.setattr(settings, "feature_enable_automations", True)
    monkeypatch.setattr(settings, "automation_start_spread_seconds", 0)
    monkeypatch.setattr(executing.clock, "now", lambda: NOW)
    return caught


@pytest.fixture
def fake_recipe(monkeypatch: pytest.MonkeyPatch) -> FakeRecipe:
    recipe = FakeRecipe()
    monkeypatch.setattr(registry, "_RECIPES", {"fake": recipe.as_recipe()})
    return recipe


async def add_connection(
    world: World, name: str = "Google Drive", *, status: str = "active"
) -> ConnectorConnection:
    provider = ConnectorProvider(
        key=f"fake-{uuid4().hex[:8]}", display_name=name, auth_type="oauth2"
    )
    world.session.add(provider)
    await world.session.flush()
    connection = ConnectorConnection(
        organization_id=world.organization_id,
        provider_id=provider.id,
        display_name=name,
        status=status,
        # Before NOW, whatever the clock of the computer says.
        created_at=NOW - timedelta(days=1),
        updated_at=NOW - timedelta(days=1),
    )
    world.session.add(connection)
    await world.session.commit()
    return connection


async def add_synced_document(
    world: World, connection: ConnectorConnection, name: str, **values: Any
) -> Document:
    """A document that came from a connector item."""
    item = ExternalItem(
        organization_id=world.organization_id,
        connection_id=connection.id,
        provider_item_id=uuid4().hex,
        item_type="cloud_file",
        title=name,
        source_url="https://files.example.test/item",
        content_hash=uuid4().hex * 2,
        source_updated_at=NOW - timedelta(days=30),
    )
    world.session.add(item)
    await world.session.flush()
    document = await add_document(world, name, connector_external_item_id=item.id, **values)
    world.session.add(
        SourceDocument(
            organization_id=world.organization_id,
            document_id=document.id,
            external_item_id=item.id,
            content_hash=item.content_hash,
            sync_version=1,
            status="active",
        )
    )
    await world.session.commit()
    return document


async def add_sync_run(
    world: World,
    connection: ConnectorConnection,
    status: str,
    *,
    completed_at: datetime | None,
    code: str | None = None,
) -> None:
    job = ConnectorSyncJob(
        organization_id=world.organization_id, connection_id=connection.id, name="Sync"
    )
    world.session.add(job)
    await world.session.flush()
    world.session.add(
        ConnectorSyncRun(
            organization_id=world.organization_id,
            sync_job_id=job.id,
            connection_id=connection.id,
            status=status,
            sync_version=1,
            completed_at=completed_at,
            error_message="A secret message of the provider" if code else None,
            error_details_json={"code": code} if code else {},
        )
    )
    await world.session.commit()


async def deny(world: World, document: Document, user: User) -> None:
    """Take away the right to use a document as a source."""
    world.session.add(
        ResourceAccessDeny(
            organization_id=world.organization_id,
            user_id=user.id,
            principal_type="user",
            principal_value=str(user.id),
            resource_type="document",
            resource_id=str(document.id),
            action="cite",
            status="active",
        )
    )
    await world.session.commit()


class FakeTools:
    """Model tools with answers the test chooses. Counts what a model would be asked."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, Sequence[Passage] | None]] = []
        self.searched: list[tuple[str, list[UUID]]] = []
        self.sorted: list[list[str]] = []
        self.answer: Answer | BaseException = Answer("Nothing", False, (), ())
        self.found: list[Passage] = []
        self.verdicts: list[bool | None] = []

    @property
    def model_calls(self) -> int:
        return len(self.asked) + len(self.sorted)

    async def ask(
        self, question: str, *, scope: Place, passages: Sequence[Passage] | None = None
    ) -> Answer:
        self.asked.append((question, passages))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer

    async def search(self, query: str, *, document_ids: Sequence[UUID]) -> list[Passage]:
        self.searched.append((query, list(document_ids)))
        return self.found

    async def classify(self, topic: str, passages: Sequence[Passage]) -> list[bool | None]:
        self.sorted.append([passage.filename for passage in passages])
        return self.verdicts

    def tools(self) -> ModelTools:
        return ModelTools(ask=self.ask, search=self.search, classify=self.classify)


async def run_recipe(
    world: World,
    recipe: Recipe,
    settings_values: dict[str, Any],
    automation: Automation,
    tools: FakeTools,
    *,
    owner: str = "member",
    now: datetime = NOW,
    save: bool = True,
) -> Outcome:
    """One run of a recipe as the engine makes it, with the memory of the last one."""
    session = world.session
    row = await fresh(session, automation)
    loaded = await load_owner(
        session, organization_id=world.organization_id, owner_id=world.user_id(owner)
    )
    assert loaded is not None
    outcome = await recipe.run(
        RunContext(
            organization_id=world.organization_id,
            owner_id=loaded.user_id,
            principal=loaded.principal,
            settings=recipe.settings_model.model_validate(settings_values),
            timezone="Europe/Berlin",
            now=now,
            since=aware(row.last_success_at) if row.last_success_at else None,
            memory=dict(row.memory or {}),
            last_fingerprint=row.last_fingerprint,
            automation_id=row.id,
            preview=False,
            sessions=same_session(session),
            tools=tools.tools(),
        )
    )
    if save:
        row.last_success_at, row.last_fingerprint = now, outcome.fingerprint
        if outcome.memory is not None:
            row.memory = dict(outcome.memory)
        if outcome.seen is not None:
            await _save_seen(session, row, outcome.seen)
        await session.commit()
    return outcome


def contents(outcome: Outcome, **match: Any) -> list[dict[str, Any]]:
    """Contents of the parts that have these values."""
    return [
        part.content
        for part in outcome.parts
        if all(part.content.get(key) == value for key, value in match.items())
    ]
