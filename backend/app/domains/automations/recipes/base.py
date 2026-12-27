"""The contract between the engine and a recipe (AU-03).

A recipe reads through ``RunContext`` and returns an ``Outcome``. It saves nothing, sends
nothing, and cannot reach a model except through ``ask``, ``search``, and ``classify``, which
check the budget first.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.automations.schemas.choices import Place, Schedule, ScheduleKind
from app.models.automation_result import AutomationPartType


class RecipeSettings(BaseModel):
    """Settings every recipe has. IDs and what the person typed; unknown fields are refused."""

    model_config = ConfigDict(extra="forbid")

    scope: Place = Field(default_factory=Place)


@dataclass(frozen=True)
class SourceRef:
    document_id: UUID
    cited: bool = True


@dataclass(frozen=True)
class Part:
    """One piece of a result, shown only to readers of all its ``sources``."""

    type: AutomationPartType
    content: dict[str, Any]
    sources: tuple[SourceRef, ...] = ()


@dataclass(frozen=True)
class SeenUpdate:
    """The new memory of a change list: document and change marker."""

    markers: Mapping[UUID, str]


@dataclass(frozen=True)
class Outcome:
    news: bool
    parts: tuple[Part, ...] = ()
    # Numbers for the list and the notice, such as ``{"new": 2, "changed": 1}``.
    counts: Mapping[str, int] = field(default_factory=dict)
    documents_checked: int = 0
    documents_changed: int = 0
    fingerprint: str | None = None
    # ``None`` leaves what the automation remembers as it is.
    memory: Mapping[str, Any] | None = None
    seen: SeenUpdate | None = None


@dataclass(frozen=True)
class Passage:
    """A piece of text of one document, as the search returns it."""

    document_id: UUID
    chunk_id: UUID
    filename: str
    text: str
    page: int | None = None
    score: float = 0.0


@dataclass(frozen=True)
class Citation:
    index: int
    document_id: UUID
    chunk_id: UUID | None
    filename: str
    page: int | None
    snippet: str


@dataclass(frozen=True)
class Answer:
    text: str
    found: bool
    citations: tuple[Citation, ...]
    # Every document the model was given, cited or not.
    document_ids: tuple[UUID, ...]


class Ask(Protocol):
    async def __call__(
        self, question: str, *, scope: Place, passages: Sequence[Passage] | None = None
    ) -> Answer: ...


class Search(Protocol):
    async def __call__(self, query: str, *, document_ids: Sequence[UUID]) -> list[Passage]: ...


class Classify(Protocol):
    async def __call__(self, topic: str, passages: Sequence[Passage]) -> list[bool | None]: ...


@dataclass(frozen=True)
class ModelTools:
    ask: Ask
    search: Search
    classify: Classify


@dataclass(frozen=True)
class RunContext:
    organization_id: UUID
    owner_id: UUID
    principal: AuthenticatedPrincipal
    settings: Any
    timezone: str
    now: datetime
    # The last successful run; ``None`` on the first one and in previews.
    since: datetime | None
    memory: Mapping[str, Any]
    last_fingerprint: str | None
    automation_id: UUID
    preview: bool
    # Opens a short read session bound to the organization.
    sessions: Callable[[], AbstractAsyncContextManager[AsyncSession]]
    tools: ModelTools


@dataclass(frozen=True)
class Recipe:
    key: str
    # Raised when the recipe's output changes; part of the fingerprint.
    version: int
    settings_model: type[RecipeSettings]
    schedules: tuple[ScheduleKind, ...]
    default_schedule: Schedule
    run: Callable[[RunContext], Awaitable[Outcome]]
    # False: the recipe never calls a model and runs also when the budget is used up.
    uses_model: bool = True
    # Empty: everybody who may use chat.
    roles: frozenset[str] = frozenset()
    # Events that move the next check of an ``on_change`` automation forward.
    wake_on: frozenset[str] = frozenset()
    # Shows the present state, so a late run is still right.
    catch_up: bool = False

    def allows(self, role: str) -> bool:
        return not self.roles or role in self.roles
