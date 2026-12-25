"""Compares a text with the organization's topic detectors (R19-05, D25).

The topic's name, description, and examples and the passages of the text are embedded with the
organization's embedding model. A passage's similarity gives ``high``, ``medium``, or ``low``;
``medium`` is confirmed by the utility model. The most similar passage of every topic is asked
about first, then the second of every topic, and so on, several at a time, up to
``AI_SECURITY_TOPIC_CONFIRM_MAX_PER_RUN`` calls per text, the daily limits of ``topic_cache``,
and the caller's time. A passage without an answer stays ``medium`` (``confirmed=False``) and is
asked about again next time. Every answer is cached as it arrives, without text, so a check
that ran out of time continues where it stopped. Model use is written as usage events tagged
``ai_security``.
"""

from __future__ import annotations

import asyncio
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from time import monotonic
from typing import Any
from uuid import UUID

from app.application.ai_security import topic_cache
from app.core.config import settings
from app.core.llm_call_context import llm_task, llm_usage_ledger
from app.core.logging import get_logger
from app.core.metrics_ai_security import (
    TOPIC_CONFIRMATIONS_TOTAL,
    TOPIC_COST_USD_TOTAL,
    TOPIC_ERRORS_TOTAL,
    count,
)
from app.db.session import SessionLocal
from app.db.tenant_context import tenant_context_scope
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.ai.pricing import estimate_cost
from app.domains.ai.profile.schemas import TaskType
from app.domains.ai.profile.service import (
    resolve_task_profile_cached,
    resolve_utility_profile_cached,
)
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.ai.providers.protocols import EmbeddingProvider, EmbeddingRequest
from app.domains.ai_security.content.engine import (
    Detection,
    DetectorSpec,
    Segment,
    at_least,
    locate,
)
from app.domains.ai_security.content.topics import (
    band_of,
    best_similarities,
    confirm_request,
    parse_confirmation,
    reference_texts,
    result_key,
    split_passages,
    unit,
)
from app.domains.chat.services.aux_llm import (
    AuxCallUsage,
    AuxRoute,
    resolve_aux_route,
    usage_from_response,
)
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.chat.services.untrusted_context import new_context_boundary
from app.models.ai_content import ConfidenceBand, ContentDetectorKind

USAGE_EVENT = "ai_security.topic_check"
USAGE_TASK = "ai_security"
_EMBED_BATCH = 64
_MAX_REFERENCES = 256
_logger = get_logger("events.ai_security")
_references: OrderedDict[tuple[UUID, UUID, int, str], list[list[float]]] = OrderedDict()

SessionFactory = Callable[[], Any]
Judgement = topic_cache.Judgement
_UNKNOWN = Judgement(ConfidenceBand.low, True, 0.0)


def _time_left(deadline: float | None) -> float | None:
    return None if deadline is None else max(0.0, deadline - monotonic())


@dataclass
class _Run:
    organization_id: UUID
    user_id: UUID | None
    route: AuxRoute
    embedding_model: str
    provider: EmbeddingProvider
    lane: topic_cache.Lane
    deadline: float | None
    confirmations_left: int
    embedding_tokens: int = 0
    calls: list[AuxCallUsage] = field(default_factory=list)


def forget_references() -> None:
    _references.clear()


async def _start(
    session_factory: SessionFactory,
    organization_id: UUID,
    user_id: UUID | None,
    lane: topic_cache.Lane,
    deadline: float | None,
) -> _Run:
    async with session_factory() as session:
        chat = await resolve_task_profile_cached(
            session, organization_id=organization_id, task_type=TaskType.chat
        )
        utility = await resolve_utility_profile_cached(
            session, organization_id=organization_id, chat_profile=chat
        )
    retrieval = QueryRetrievalService()
    await retrieval.refresh_index_target()
    return _Run(
        organization_id=organization_id,
        user_id=user_id,
        route=resolve_aux_route(utility),
        embedding_model=retrieval.embedding_model,
        provider=retrieval.target_embedding_provider(),
        lane=lane,
        deadline=deadline,
        confirmations_left=settings.ai_security_topic_confirm_max_per_run,
    )


async def _embed(run: _Run, texts: Sequence[str]) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), _EMBED_BATCH):
        batch = list(texts[start : start + _EMBED_BATCH])
        with llm_task(USAGE_TASK):
            response = await asyncio.wait_for(
                run.provider.embed(EmbeddingRequest(texts=batch, model=run.embedding_model)),
                _time_left(run.deadline),
            )
        if len(response.vectors) != len(batch):
            raise RuntimeError("Embedding response is incomplete")
        run.embedding_tokens += max(0, response.prompt_tokens)
        vectors.extend(response.vectors)
    return vectors


async def _topic_vectors(run: _Run, spec: DetectorSpec) -> list[list[float]]:
    key = (run.organization_id, spec.id, spec.version, run.embedding_model)
    known = _references.get(key)
    if known is None:
        known = [unit(vector) for vector in await _embed(run, reference_texts(spec))]
        _references[key] = known
        while len(_references) > _MAX_REFERENCES:
            _references.popitem(last=False)
    else:
        _references.move_to_end(key)
    return known


async def _confirm(run: _Run, spec: DetectorSpec, passage: str) -> bool | None:
    """Ask the utility model; ``None`` when it was not asked or gave no usable answer."""
    refused = await topic_cache.take_confirmation(
        run.organization_id, lane=run.lane, user_id=run.user_id
    )
    if refused is not None:
        count(TOPIC_CONFIRMATIONS_TOTAL, outcome=refused)
        return None
    try:
        provider = default_provider_factory.get_chat_provider(run.route.provider_key)
        request = confirm_request(
            spec, passage, model=run.route.model_name, boundary=new_context_boundary()
        )
        with llm_task(USAGE_TASK):
            response = await asyncio.wait_for(
                provider.complete(request), settings.ai_security_topic_confirm_timeout_seconds
            )
    except Exception as exc:
        count(TOPIC_CONFIRMATIONS_TOTAL, outcome="failed")
        _logger.warning(
            "ai_security.topic_confirm_failed",
            organization_id=str(run.organization_id),
            detector_id=str(spec.id),
            error_type=type(exc).__name__,
        )
        return None
    run.calls.append(usage_from_response(run.route, response))
    answer = parse_confirmation(response.content)
    outcome = {True: "confirmed", False: "rejected", None: "invalid"}[answer]
    count(TOPIC_CONFIRMATIONS_TOTAL, outcome=outcome)
    return answer


@dataclass
class _Board:
    """What is known of every topic (row) and passage (column)."""

    topics: Sequence[DetectorSpec]
    texts: Sequence[str]
    keys: list[list[str]]
    known: list[list[Judgement]]

    def decided(self, number: int) -> bool:
        """A high or confirmed passage makes the text a match: weaker ones cost nothing."""
        return any(
            item.settled and at_least(item.band, ConfidenceBand.medium)
            for item in self.known[number]
        )

    def open_questions(self) -> deque[tuple[int, int]]:
        """``(topic, passage)`` to confirm: the best of every topic, then the second best."""
        ranked: list[tuple[int, float, int, int]] = []
        for number, row in enumerate(self.known):
            if self.decided(number):
                continue
            waiting = sorted(
                (index for index, item in enumerate(row) if not item.settled),
                key=lambda index, row=row: -row[index].similarity,  # type: ignore[misc]
            )
            ranked += [
                (rank, -row[index].similarity, number, index) for rank, index in enumerate(waiting)
            ]
        return deque((number, index) for _, _, number, index in sorted(ranked))


async def _settle(run: _Run, board: _Board) -> None:
    waiting = board.open_questions()

    async def ask() -> None:
        while waiting:
            number, index = waiting.popleft()
            if board.decided(number):
                continue
            if run.confirmations_left <= 0:
                count(TOPIC_CONFIRMATIONS_TOTAL, outcome="over_run_limit")
                continue
            run.confirmations_left -= 1
            answer = await _confirm(run, board.topics[number], board.texts[index])
            if answer is None:
                continue
            band = ConfidenceBand.medium if answer else ConfidenceBand.low
            result = Judgement(band, True, board.known[number][index].similarity)
            board.known[number][index] = result
            await topic_cache.write(run.organization_id, {board.keys[number][index]: result})

    parallel = min(settings.ai_security_topic_confirm_parallel, len(waiting))
    if not parallel:
        return
    tasks = [asyncio.create_task(ask()) for _ in range(parallel)]
    try:
        _, late = await asyncio.wait(tasks, timeout=_time_left(run.deadline))
        if late:
            count(TOPIC_CONFIRMATIONS_TOTAL, len(late) + len(waiting), outcome="timeout")
    finally:
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, Exception):
                raise result


def _detection(
    spec: DetectorSpec,
    segments: Sequence[Segment],
    owners: Sequence[int],
    results: Sequence[Judgement],
    truncated: bool,
) -> Detection:
    matched = [
        (owner, band)
        for owner, (band, _, _) in zip(owners, results, strict=True)
        if at_least(band, ConfidenceBand.medium)
    ]
    high = any(band is ConfidenceBand.high for _, band in matched)
    hits = Counter(owner for owner, _ in matched)
    return Detection(
        detector_id=spec.id,
        kind=spec.kind,
        version=spec.version,
        count=len(matched),
        band=ConfidenceBand.high if high else ConfidenceBand.medium,
        locations=locate(segments, hits, limit=settings.ai_security_finding_max_locations),
        categories=((spec.kind.value, len(matched)),) if matched else (),
        error="text_too_long" if truncated else None,
        confirmed=not matched
        or any(item.settled and item.band is not ConfidenceBand.low for item in results),
    )


async def _match(
    run: _Run, topics: Sequence[DetectorSpec], segments: Sequence[Segment]
) -> list[Detection]:
    passages, truncated = split_passages(segments)
    owners = [number for number, _ in passages]
    # The same passage twice is judged once.
    texts = list(dict.fromkeys(text for _, text in passages))
    utility = f"{run.route.reported_provider_key}/{run.route.model_name}"
    keys = [
        [
            result_key(spec, text, embedding_model=run.embedding_model, utility=utility)
            for text in texts
        ]
        for spec in topics
    ]
    flat = await topic_cache.read(run.organization_id, [key for row in keys for key in row])
    before = [flat[i * len(texts) : (i + 1) * len(texts)] for i in range(len(topics))]
    known = [[value or _UNKNOWN for value in row] for row in before]
    missing = [index for index in range(len(texts)) if any(row[index] is None for row in before)]
    if missing:
        vectors = await _embed(run, [texts[index] for index in missing])
        references = [await _topic_vectors(run, spec) for spec in topics]
        scores = await asyncio.to_thread(best_similarities, vectors, references)
        fresh: dict[str, Judgement] = {}
        for number in range(len(topics)):
            for index, score in zip(missing, scores[number], strict=True):
                if before[number][index] is None:
                    band = band_of(score)
                    result = Judgement(band, band is not ConfidenceBand.medium, score)
                    known[number][index] = fresh[keys[number][index]] = result
        await topic_cache.write(run.organization_id, fresh)
    await _settle(run, _Board(topics, texts, keys, known))
    place = {text: index for index, text in enumerate(texts)}
    return [
        _detection(
            spec,
            segments,
            owners,
            [row[place[text]] for _, text in passages],
            truncated,
        )
        for spec, row in zip(topics, known, strict=True)
    ]


async def _record_usage(session_factory: SessionFactory, run: _Run) -> None:
    if not run.calls and not run.embedding_tokens:
        return
    repository = UsageRepository()
    try:
        embedding_cost = estimate_cost(
            settings.embedding_default_provider,
            run.embedding_model,
            input_tokens=run.embedding_tokens,
            kind="embedding",
        )
        confirmation_cost = sum((call.cost_usd or Decimal(0) for call in run.calls), Decimal(0))
        count(TOPIC_COST_USD_TOTAL, float(embedding_cost), stage="embedding")
        count(TOPIC_COST_USD_TOTAL, float(confirmation_cost), stage="confirmation")
        async with session_factory() as session:
            if run.embedding_tokens:
                await repository.create_usage_event(
                    session,
                    organization_id=run.organization_id,
                    user_id=run.user_id,
                    event_type=USAGE_EVENT,
                    model_name=run.embedding_model,
                    input_tokens=run.embedding_tokens,
                    output_tokens=0,
                    cost_usd=embedding_cost,
                    cached_input_tokens=0,
                    task_type=USAGE_TASK,
                    metadata={"feature": USAGE_TASK, "stage": "embedding"},
                )
            if run.calls:
                await repository.create_usage_event(
                    session,
                    organization_id=run.organization_id,
                    user_id=run.user_id,
                    event_type=USAGE_EVENT,
                    provider_key=run.route.reported_provider_key,
                    model_name=run.route.model_name,
                    input_tokens=sum(call.prompt_tokens for call in run.calls),
                    output_tokens=sum(call.completion_tokens for call in run.calls),
                    cost_usd=confirmation_cost,
                    cached_input_tokens=sum(call.cached_tokens for call in run.calls),
                    task_type=USAGE_TASK,
                    metadata={
                        "feature": USAGE_TASK,
                        "stage": "confirmation",
                        "calls": len(run.calls),
                    },
                )
            await session.commit()
    except Exception as exc:
        _logger.error(
            "ai_security.topic_usage_failed",
            organization_id=str(run.organization_id),
            error_type=type(exc).__name__,
        )


async def match_topics(
    organization_id: UUID,
    specs: Sequence[DetectorSpec],
    segments: Sequence[Segment],
    *,
    user_id: UUID | None = None,
    lane: topic_cache.Lane = "background",
    budget_seconds: float | None = None,
    session_factory: SessionFactory = SessionLocal,
) -> list[Detection]:
    """One ``Detection`` per topic spec. A failure gives ``error="failed"``, and passages that
    could not be compared within ``budget_seconds`` give ``error="timeout"``, never an
    exception. Usage is recorded also when the caller cancels the check."""
    topics = [spec for spec in specs if spec.kind is ContentDetectorKind.topic]
    if not topics or not any(segment.text.strip() for segment in segments):
        return [Detection(spec.id, spec.kind, spec.version) for spec in topics]
    deadline = None if budget_seconds is None else monotonic() + budget_seconds
    run: _Run | None = None
    with tenant_context_scope(organization_id), llm_usage_ledger():
        try:
            run = await _start(session_factory, organization_id, user_id, lane, deadline)
            return await _match(run, topics, segments)
        except Exception as exc:
            error = "timeout" if isinstance(exc, TimeoutError) else "failed"
            count(TOPIC_ERRORS_TOTAL, reason=error)
            _logger.warning(
                "ai_security.topic_check_failed",
                organization_id=str(organization_id),
                reason=error,
                error_type=type(exc).__name__,
            )
            return [Detection(spec.id, spec.kind, spec.version, error=error) for spec in topics]
        finally:
            if run is not None:
                await asyncio.shield(_record_usage(session_factory, run))
