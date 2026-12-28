"""Shared builders of the outbound guard tests (1.9.0, R19-07)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import outbound_content
from app.core.metrics import registry as metrics
from app.domains.ai_security.content.engine import Detection
from app.models.ai_content import ConfidenceBand, ContentDetectorKind
from app.models.ai_security import AiSecurityPolicy
from app.models.usage import AuditLog

SSN = "123-45-6789"
# The built-in pattern skips addresses at example.com.
MAIL = "jane.roe@acme-corp.io"


async def add_policy(
    session: AsyncSession, org_id: UUID, detector: str = "sensitive_output", **values: Any
) -> AiSecurityPolicy:
    fields: dict[str, Any] = {
        "organization_id": org_id,
        "name": f"{detector} {uuid4().hex[:6]}",
        "detector": detector,
        "enabled": True,
        "severity": "high",
        "thresholds": {},
        "action": "block",
        **values,
    }
    policy = AiSecurityPolicy(**fields)
    session.add(policy)
    await session.commit()
    return policy


async def guard_audit(session: AsyncSession, org_id: UUID) -> list[AuditLog]:
    stmt = (
        select(AuditLog)
        .where(AuditLog.organization_id == org_id, AuditLog.action.like("ai_security.outbound.%"))
        .order_by(AuditLog.created_at)
    )
    return list((await session.execute(stmt)).scalars().all())


def checks_counted(point: str, outcome: str) -> float:
    labels = {"point": point, "outcome": outcome}
    return metrics.get_sample_value("rudix_ai_security_outbound_checks_total", labels) or 0.0


class FakeTopics:
    """Stands in for the matcher: every topic is found with ``values`` when ``word`` occurs."""

    def __init__(self, word: str = "layoff", **values: Any) -> None:
        self.word = word
        self.values = {"count": 1, "band": ConfidenceBand.high, "confirmed": True, **values}
        self.calls = 0

    async def __call__(
        self, org_id: UUID, topics: Sequence[Any], segments: Sequence[Any], **_: Any
    ) -> list[Detection]:
        self.calls += 1 if topics else 0
        hit = any(self.word in segment.text.lower() for segment in segments)
        return [
            Detection(item.id, ContentDetectorKind.topic, item.version, **self.values)
            if hit
            else Detection(item.id, ContentDetectorKind.topic, item.version)
            for item in topics
        ]


def fake_topics(monkeypatch: Any, **values: Any) -> FakeTopics:
    matcher = FakeTopics(**values)
    monkeypatch.setattr(outbound_content, "match_topics", matcher)
    return matcher
