"""Run detectors of every kind on a text (R19-05): patterns in a thread, topics by embedding."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from uuid import UUID

from app.application.ai_security.topic_matching import SessionFactory, match_topics
from app.core.metrics_ai_security import DETECTOR_TIMEOUTS_TOTAL, count
from app.db.session import SessionLocal
from app.domains.ai_security.content.engine import (
    Detection,
    DetectorSpec,
    Segment,
    run_text_detectors,
)


async def detect(
    organization_id: UUID,
    specs: Sequence[DetectorSpec],
    segments: Sequence[Segment],
    *,
    user_id: UUID | None = None,
    session_factory: SessionFactory = SessionLocal,
) -> list[Detection]:
    """One ``Detection`` per spec, in the order of ``specs``."""
    found = await asyncio.to_thread(run_text_detectors, specs, segments)
    count(DETECTOR_TIMEOUTS_TOTAL, sum(item.error == "timeout" for item in found))
    found += await match_topics(
        organization_id, specs, segments, user_id=user_id, session_factory=session_factory
    )
    by_id = {item.detector_id: item for item in found}
    return [by_id[spec.id] for spec in specs]
