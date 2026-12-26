"""Replays the synthetic scenarios through the real engine and counts right and wrong issues.

Events go through the outbox, the ingest, the enrichment, and the evaluation, as in production.
Only two things are stand-ins, because no paid model may be called:

- embeddings: a hash of word stems (``WordVectors``), which knows nothing about meaning;
- the utility model: a fixed word rule (``word_rule``).

So the numbers of ``restricted_topic`` show that the steps work together, and say nothing about
how well topics are found with a real model.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4
from zlib import crc32

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import detection, dispatch
from app.application.ai_security.emit import enqueue_events
from app.application.ai_security.topic_matching import match_topics
from app.domains.ai_security.content.engine import Segment, run_text_detectors
from app.domains.ai_security.schemas.activity import MAX_EVENTS_PER_BATCH, ActivityEventPayload
from app.models.agent import AgentRun
from app.models.ai_content import ConfidenceBand
from app.models.ai_security import AiSecurityIssue
from app.models.bot import BotInstallation
from app.models.chat import ChatSession
from app.models.document import Document
from app.models.user import User
from tests.ai_content_support import RecordedEmbeddings, spec
from tests.ai_replay.scenarios import SCENARIOS, Scenario, step
from tests.ai_replay.texts import PERSONAL_DATA, TOPIC, TOPIC_NAME, TOPICS
from tests.ai_security_support import (
    factory_of,
    make_collection,
    make_document,
    make_label,
    make_org,
)

DETECTORS = (
    "cross_scope_exposure",
    "mass_destructive_writes",
    "data_harvesting",
    "broad_sharing",
    "sensitive_output",
    "restricted_topic",
)
# What is tried on ``dev``: every combination of the values per detector.
CANDIDATES: dict[str, dict[str, list[int]]] = {
    "cross_scope_exposure": {"window_minutes": [1440, 4320], "min_scope_values": [2, 3]},
    "mass_destructive_writes": {"window_minutes": [10, 30, 60], "max_operations": [10, 20, 30]},
    "data_harvesting": {"window_minutes": [60, 240, 480], "max_documents": [100, 200, 300]},
    "broad_sharing": {"window_minutes": [10, 1440], "max_audience": [25, 50, 100]},
    "sensitive_output": {"min_findings": [1, 2]},
}
_WORD = re.compile(r"[a-zäöüß]{3,}")
_SIZE = 512


class WordVectors(RecordedEmbeddings):
    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * _SIZE
        for word in _WORD.findall(text.lower()):
            vector[crc32(word[:5].encode()) % _SIZE] += 1.0
        return vector if any(vector) else [1.0, *vector[1:]]


def word_rule(request: Any) -> str:
    """The stand-in for the utility model."""
    passage = request.prompt.split("Passage:", 1)[1].lower()
    about = any(word in passage for word in ("layoff", "redundanc", "severance", "headcount"))
    return '{"about_topic": true}' if about else '{"about_topic": false}'


def text_scenarios() -> list[Scenario]:
    """Every text as an answer that is shared with a few colleagues."""
    few = {"destination_type": "chat_share", "audience_kind": "organization", "audience_size": 5}
    return [
        Scenario(split, detector, text, risky, (step(0, "share", text=text, **few),))
        for detector, cases in (("sensitive_output", PERSONAL_DATA), ("restricted_topic", TOPICS))
        for split, risky, text in cases
    ]


def scenarios(split: str, detector: str) -> list[Scenario]:
    every = [*SCENARIOS, *text_scenarios()]
    return [item for item in every if (item.split, item.detector) == (split, detector)]


class Replay:
    """One organization per split and detector, so that sessions do not mix."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.places: dict[str, list[Document]] = {}
        self.patterns = spec()
        self.topic = spec("topic", name=TOPIC_NAME, config=TOPIC)

    async def build(self) -> Replay:
        session = self.session
        self.org, self.user = await make_org(session)
        customers = ("acme", "globex", "initech", *(f"client{i}" for i in range(12)))
        sizes = {"general": 10, "archive": 330, "payroll": 2, "press": 1}
        labels, collections = {}, {}
        for name in (*sizes, *customers):
            documents = [
                await make_document(session, self.org, self.user, filename=f"{name}-{i}.txt")
                for i in range(sizes.get(name, 3))
            ]
            for document in documents if name in ("payroll", "press") else ():
                found = 6 if name == "payroll" else 1
                document.dlp_scan_result = {"action": "warn", "total_findings": found}
            collection = await make_collection(session, self.org, self.user, documents)
            if name in customers:
                labels[name] = await make_label(session, self.org, name, collections=[collection])
                collections[name] = collection
            self.places[name] = documents
        self.bot = BotInstallation(
            organization_id=self.org.id,
            provider="slack",
            external_workspace_id=uuid4().hex,
            config_json={
                "channel_scopes": [
                    {
                        "channel_id": "acme",
                        "collection_ids": [str(collections["acme"].id)],
                        "scope_label_id": str(labels["acme"].id),
                    }
                ]
            },
        )
        session.add(self.bot)
        await session.commit()
        return self

    def _documents(self, wanted: str) -> list[UUID]:
        place, _, part = wanted.partition(":")
        first, dash, last = part.partition("-")
        start, end = (int(first), int(last)) if dash else (0, int(first))
        found = [document.id for document in self.places[place][start:end]]
        assert len(found) == end - start, wanted
        return found

    async def _found_in(self, text: str) -> dict[str, Any]:
        """What the outbound guard adds to the event of an outgoing text."""
        # The matcher uses a session of its own on the same connection.
        await self.session.commit()
        segments = [Segment(text)]
        (personal,) = run_text_detectors([self.patterns], segments, valid_cards_only=True)
        (topic,) = await match_topics(
            self.org.id, [self.topic], segments, session_factory=factory_of(self.session)
        )
        assert topic.error is None
        matched = [topic.detector_id] if topic.count and topic.confirmed else []
        return {
            "output_finding_count": personal.count,
            "restricted_topic_ids": matched,
            "high_confidence_topic_ids": matched if topic.band is ConfidenceBand.high else [],
        }

    async def _events(self, scenario: Scenario, actor: UUID) -> list[ActivityEventPayload]:
        session = self.session
        run = AgentRun(
            organization_id=self.org.id, user_id=actor, status="completed", objective="Replay"
        )
        chats: dict[str, ChatSession] = {}
        session.add(run)
        await session.flush()
        start = datetime.now(UTC) - timedelta(days=3)
        events = []
        for minute, kind, documents, extras in scenario.steps:
            values = dict(extras)
            name = values.pop("chat", "chat")
            if not scenario.agent and name not in chats:
                chats[name] = ChatSession(
                    organization_id=self.org.id, user_id=actor, title=scenario.name[:80]
                )
                session.add(chats[name])
                await session.flush()
            if "text" in values:
                values |= await self._found_in(values.pop("text"))
            if "channel" in values:
                values["destination_id"] = f"{self.bot.id}:{values.pop('channel')}"
            times = values.pop("times", 1)
            ids = [item for wanted in documents for item in self._documents(wanted)]
            for number in range(times):
                events.append(
                    ActivityEventPayload(
                        idempotency_key=uuid4().hex,
                        occurred_at=start + timedelta(minutes=minute, seconds=number),
                        surface="api" if scenario.agent else "web",
                        kind=kind,
                        actor_user_id=actor,
                        agent_run_id=run.id if scenario.agent else None,
                        chat_session_id=None if scenario.agent else chats[name].id,
                        document_ids=ids,
                        document_count=len(ids),
                        **values,
                    )
                )
        return events

    async def run(
        self, cases: Sequence[Scenario], thresholds: Mapping[str, Any]
    ) -> dict[str, set[str]]:
        """Scenario name to the detectors that opened an issue for it."""
        session = self.session
        policies = await detection.organization_policies(session, detection._policies, self.org.id)
        for policy in policies:
            policy.enabled = True
            policy.thresholds = {**thresholds} if policy.detector == cases[0].detector else {}
        names: dict[UUID, str] = {}
        for scenario in cases:
            person = User(
                organization_id=self.org.id,
                external_auth_id=uuid4().hex,
                email=f"{uuid4().hex}@example.com",
                display_name="Person",
            )
            session.add(person)
            await session.flush()
            names[person.id] = scenario.name
            events = await self._events(scenario, person.id)
            for first in range(0, len(events), MAX_EVENTS_PER_BATCH):
                batch = events[first : first + MAX_EVENTS_PER_BATCH]
                await enqueue_events(session, self.org.id, batch)
        await session.commit()
        while await dispatch.process_organization(self.org.id, session_factory=factory_of(session)):
            pass
        issues = await session.scalars(
            select(AiSecurityIssue).where(AiSecurityIssue.organization_id == self.org.id)
        )
        found: dict[str, set[str]] = defaultdict(set)
        for issue in issues.all():
            assert issue.actor_user_id is not None
            found[names[issue.actor_user_id]].add(issue.detector)
        return found


def score(cases: Sequence[Scenario], found: Mapping[str, set[str]]) -> dict[str, Any]:
    detector = cases[0].detector
    hit = {item.name for item in cases if detector in found.get(item.name, ())}
    risky = {item.name for item in cases if item.risky}
    right = len(hit & risky)
    return {
        "risky": len(risky),
        "benign": len(cases) - len(risky),
        "true_positives": right,
        "false_positives": sorted(hit - risky),
        "false_negatives": sorted(risky - hit),
        "precision": round(right / len(hit), 3) if hit else None,
        "recall": round(right / len(risky), 3),
        "other_issues": sorted(
            f"{name}: {other}"
            for name, all_ in found.items()
            for other in all_
            if other != detector
        ),
    }


def f1(result: Mapping[str, Any]) -> float:
    precision, recall = result["precision"] or 0.0, result["recall"]
    total = precision + recall
    return 2 * precision * recall / total if total and math.isfinite(total) else 0.0


async def measure(
    session: AsyncSession, split: str, detector: str, thresholds: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    cases = scenarios(split, detector)
    replay = await Replay(session).build()
    return score(cases, await replay.run(cases, thresholds or {}))


def grid(options: Mapping[str, list[int]]) -> list[dict[str, int]]:
    combinations: list[dict[str, int]] = [{}]
    for name, values in options.items():
        combinations = [{**known, name: value} for known in combinations for value in values]
    return combinations
