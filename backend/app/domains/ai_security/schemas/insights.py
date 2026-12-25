"""Responses of the insight API (R19-08).

``state`` tells zero from "no data": on a day marked ``no_data`` nobody watched, so its counts
are null. Days are UTC. Nothing here names a person or a document.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel

from app.models.ai_security import DetectorKey, IssueSource, ThreatType


class DayState(StrEnum):
    data = "data"
    no_data = "no_data"


class Period(BaseModel):
    first_day: date
    last_day: date
    # Days of the period that were not watched; they add nothing to the total.
    days_without_data: int


class TrendDay(BaseModel):
    day: date
    state: DayState
    issues: int | None
    by_threat_type: dict[ThreatType, int] | None


class TrendsResponse(Period):
    total: int
    by_threat_type: dict[ThreatType, int]
    days: list[TrendDay]


class TopicDay(BaseModel):
    day: date
    state: DayState
    high: int | None
    medium: int | None


class TopicTotal(BaseModel):
    topic_id: UUID
    # Null when the topic no longer exists.
    name: str | None
    high: int
    medium: int


class TopicsResponse(Period):
    """An answer about two topics counts once for each of them."""

    total: int
    days: list[TopicDay]
    # The 20 topics that were found most often.
    topics: list[TopicTotal]


class SourcePolicy(BaseModel):
    policy_id: UUID | None
    name: str | None
    detector: DetectorKey | None
    issues: int


class SourceIssues(BaseModel):
    source: IssueSource
    # Always null: agents are not records of their own yet.
    agent_id: UUID | None
    issues: int
    policies: list[SourcePolicy]


class AgentsResponse(Period):
    total: int
    sources: list[SourceIssues]
