"""Scores of the passages the pipeline puts into the prompt, and the clock of one question."""

from __future__ import annotations

import re
import statistics
from collections.abc import Sequence
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.deps import default_deps
from app.application.chat.pipeline.events import ChatEvent
from app.application.chat.pipeline.pipeline import ChatPipeline
from app.application.chat.pipeline.sessions import ShortSessionScope
from app.auth.models import AuthenticatedPrincipal
from app.domains.chat.schemas.chat import ChatQueryRequest
from scripts.question_path.corpus import Asked
from scripts.question_path.world import World
from scripts.rag_precision.evaluate import compact


@dataclass
class Clock:
    """Notes when events of interest arrive, and the statements sent until the first text."""

    world: World
    started: float = 0.0
    first_text: float | None = None
    final: float | None = None
    statements_before_text: int = 0
    steps: list[tuple[str, float]] = field(default_factory=list)

    async def emit(self, event: ChatEvent) -> None:
        now = perf_counter() - self.started
        self.steps.append((event.type, now))
        if event.type == "generation.delta" and self.first_text is None:
            self.first_text = now
            self.statements_before_text = len(self.world.statements)
        if event.type == "generation.final":
            self.final = now


@dataclass(frozen=True)
class Run:
    asked: Asked
    context: ChatContext
    clock: Clock
    seconds: float
    statements: int
    prompt_tokens: int


async def ask(world: World, asked: Asked, *, rerank: bool = True, **request: Any) -> Run:
    world.statements.clear()
    before = world.model.prompt_chars
    clock = Clock(world, perf_counter())
    organization = world.organizations[0]
    context = await ChatPipeline(default_deps).run(
        ChatQueryRequest.model_validate({"question": asked.text, "rerank": rerank, **request}),
        AuthenticatedPrincipal(
            user_id=str(world.user),
            organization_id=str(organization),
            email="u@x.test",
            roles=["member"],
            auth_provider="app",
        ),
        "sse",
        clock,
        ShortSessionScope(organization_id=organization, session_factory=world.factory),
        "bench",
    )
    seconds = perf_counter() - clock.started
    tokens = (world.model.prompt_chars - before) // 4
    return Run(asked, context, clock, seconds, len(world.statements), tokens)


@dataclass(frozen=True)
class Quality:
    count: int
    # Every needed passage is in the context, and how high the first one stands.
    complete: float
    mrr: float
    passages: float
    refused: float
    prompt_tokens: float
    statements: float
    foreign: int
    # A passage of a replaced file is in the context.
    outdated: float


def _found(world: World, run: Run) -> tuple[bool, float]:
    selected = [world.chunks[c.chunk_id] for c in run.context.retrieval.selected_chunks]
    ranks = []
    for filename, words in run.asked.gold:
        wanted = re.sub(r"\s+", "", compact(words))
        ranks.append(
            next(
                (
                    rank
                    for rank, item in enumerate(selected, start=1)
                    if item.doc.filename == filename and wanted in compact(item.text)
                ),
                None,
            )
        )
    hits = [rank for rank in ranks if rank is not None]
    return len(hits) == len(ranks), 1 / min(hits) if hits else 0.0


def quality(world: World, runs: Sequence[Run]) -> dict[str, Quality]:
    kinds: dict[str, list[Run]] = {}
    for run in runs:
        kinds.setdefault(run.asked.kind, []).append(run)
        if run.asked.gold:
            kinds.setdefault("all answerable", []).append(run)
    result = {}
    for kind, group in kinds.items():
        found = [_found(world, run) for run in group]
        selected = [
            [world.chunks[c.chunk_id].doc for c in run.context.retrieval.selected_chunks]
            for run in group
        ]
        result[kind] = Quality(
            len(group),
            statistics.mean(hit for hit, _ in found),
            statistics.mean(rank for _, rank in found),
            statistics.mean(len(docs) for docs in selected),
            statistics.mean(not run.context.stream.streamed for run in group),
            statistics.mean(run.prompt_tokens for run in group),
            statistics.mean(run.statements for run in group),
            sum(getattr(doc, "org", 0) != 0 for docs in selected for doc in docs),
            statistics.mean(
                any(getattr(d, "deprecated", False) for d in docs) for docs in selected
            ),
        )
    return result


def median_ms(values: Sequence[float | None]) -> float:
    return 1000 * statistics.median(value for value in values if value is not None)
