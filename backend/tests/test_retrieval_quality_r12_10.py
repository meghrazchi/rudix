"""Retrieval quality defaults: profile hybrid weights, query filters, near-duplicate collapse,
and the calibrated not-found threshold (1.2.0, R12-10)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_b2_support import QUESTION, TEXT, install_fake_redis, make_world, run_pipeline
from chat_golden_support import SeedDoc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.stages import _retrieval_quality as quality
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.core.metrics import CHAT_RETRIEVAL_QUALITY_TOTAL
from app.domains.chat.services.near_duplicates import collapse_near_duplicates
from app.domains.chat.services.not_found_calibration import (
    CalibrationSample,
    calibrate_not_found_threshold,
    refusal_accuracy,
)
from app.domains.chat.services.query_filters import QueryFilters, extract_query_filters
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.rag_profiles.schemas.rag_profiles import RagProfileConfig
from app.models.document import Document, DocumentChunk


def _chunk(score: float, chunk_id: UUID | None = None) -> RetrievedChunk:
    return RetrievedChunk(
        document_id=uuid4(),
        chunk_id=chunk_id or uuid4(),
        filename="a.pdf",
        page_number=1,
        text="t",
        similarity_score=score,
    )


@pytest.mark.parametrize(
    ("question", "types", "year_from", "year_to"),
    [
        ("What do the PDF files say about leave?", ("pdf",), None, None),
        ("Summarise the Word documents", ("docx",), None, None),
        ("answer in the docx and the txt files", ("docx", "txt"), None, None),
        ("Is it in the PDFs?", ("pdf",), None, None),
        ("How do I export to PDF?", (), None, None),
        ("Which documents from 2023 cover leave?", (), 2023, 2023),
        ("Reports since 2021 on travel", (), 2021, None),
        ("files before 2020 about travel", (), None, 2020),
        ("documents between 2024 and 2022", (), 2022, 2024),
        ("What changed in 2023?", (), None, None),
        ("pdf files from 2022", ("pdf",), 2022, 2022),
    ],
)
def test_extract_query_filters(
    question: str, types: tuple[str, ...], year_from: int | None, year_to: int | None
) -> None:
    filters = extract_query_filters(question)
    assert filters == QueryFilters(file_types=types, year_from=year_from, year_to=year_to)
    assert filters.empty is (not types and year_from is None and year_to is None)


def test_filter_kinds_name_only_the_applied_filters() -> None:
    assert QueryFilters().kinds() == []
    assert QueryFilters(file_types=("pdf",), year_to=2020).kinds() == ["file_type", "year"]
    assert QueryFilters(year_from=2020).kinds() == ["year"]


def test_collapse_keeps_the_best_scored_of_each_hash_and_the_order() -> None:
    a, b, c, d = _chunk(0.5), _chunk(0.9), _chunk(0.7), _chunk(0.6)
    hashes = {a.chunk_id: "h1", b.chunk_id: "h1", c.chunk_id: None, d.chunk_id: "h2"}

    result = collapse_near_duplicates([a, b, c, d], hashes)

    assert result.chunks == [b, c, d]
    assert result.collapsed_count == 1
    assert collapse_near_duplicates([a, b], {}).collapsed_count == 0


def test_calibration_picks_the_best_threshold_and_the_smallest_change() -> None:
    samples = [
        CalibrationSample(0.05, False),
        CalibrationSample(0.10, False),
        CalibrationSample(0.40, True),
        CalibrationSample(0.60, True),
        CalibrationSample(0.30, False),
    ]
    result = calibrate_not_found_threshold(samples, current_threshold=0.2)

    assert result.refusal_accuracy == 1.0
    assert 0.3 < result.threshold <= 0.4
    assert result.current_refusal_accuracy == pytest.approx(0.8)
    assert result.sample_count == 5
    assert refusal_accuracy(samples, 0.0) == pytest.approx(0.4)
    assert refusal_accuracy([], 0.5) == 0.0
    with pytest.raises(ValueError, match="at least one sample"):
        calibrate_not_found_threshold([], current_threshold=0.2)


def _profile_ctx(config: dict[str, Any] | None) -> Any:
    profile = SimpleNamespace(config=config) if config is not None else None
    return SimpleNamespace(config=SimpleNamespace(rag_profile=profile))


def test_profile_hybrid_weights_and_threshold_override_the_deployment_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "hybrid_retrieval_vector_weight", 0.55)
    monkeypatch.setattr(settings, "hybrid_retrieval_exact_match_boost", 2.5)
    no_profile = _profile_ctx(None)
    assert quality.hybrid_weights(no_profile) == (
        settings.hybrid_retrieval_vector_weight,
        settings.hybrid_retrieval_exact_match_boost,
    )
    assert quality.not_found_threshold(no_profile) == settings.confidence_not_found_threshold

    plain = _profile_ctx({})
    assert quality.not_found_threshold(plain) == settings.confidence_not_found_threshold

    tuned = _profile_ctx(
        {"hybrid_vector_weight": 0.4, "hybrid_exact_match_boost": 2.0, "not_found_threshold": 0.33}
    )
    assert quality.hybrid_weights(tuned) == (0.4, 2.0)
    # A profile at its defaults keeps the deployment's env-tuned weights.
    assert quality.hybrid_weights(plain) == (
        settings.hybrid_retrieval_vector_weight,
        settings.hybrid_retrieval_exact_match_boost,
    )
    # The shape the RAG profile API stores: a full model_dump of the default config.
    stored = _profile_ctx(RagProfileConfig().model_dump(exclude_none=True))
    assert quality.hybrid_weights(stored) == (
        settings.hybrid_retrieval_vector_weight,
        settings.hybrid_retrieval_exact_match_boost,
    )
    half = quality.hybrid_weights(_profile_ctx({"hybrid_vector_weight": 0.4}))
    assert half == (0.4, settings.hybrid_retrieval_exact_match_boost)
    assert quality.not_found_threshold(tuned) == 0.33
    assert RagProfileConfig().not_found_threshold is None
    with pytest.raises(ValueError, match="not_found_threshold"):
        RagProfileConfig(not_found_threshold=1.5)


def _ctx(world: Any, question: str, document_ids: list[UUID] | None) -> Any:
    return SimpleNamespace(
        question=question,
        job_id="job",
        request=SimpleNamespace(organization_id=world.organization.id, user_id=world.user.id),
        scope=SimpleNamespace(document_ids=document_ids),
    )


def _counter(feature: str, result: str) -> float:
    return CHAT_RETRIEVAL_QUALITY_TOTAL.labels(feature=feature, result=result)._value.get()


async def _documents(db_session: AsyncSession, world: Any) -> dict[str, Document]:
    docs: dict[str, Document] = {}
    for key, (document_id, _chunk_id) in world.seeded.items():
        docs[key] = (
            await db_session.execute(select(Document).where(Document.id == document_id))
        ).scalar_one()
    return docs


async def test_query_filters_narrow_to_the_matching_documents_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(
        db_session,
        monkeypatch,
        docs=[SeedDoc("q1", TEXT, 0.9), SeedDoc("q2", TEXT, 0.8), SeedDoc("q3", TEXT, 0.7)],
    )
    docs = await _documents(db_session, world)
    docs["q1"].file_type = "docx"
    docs["q1"].effective_date = date(2023, 6, 1)
    docs["q2"].effective_date = None
    docs["q2"].file_type = "pdf"
    docs["q3"].file_type = "pdf"
    docs["q3"].effective_date = date(2019, 1, 1)
    docs["q2"].created_at = datetime(2018, 3, 3, tzinfo=UTC)
    await db_session.commit()
    ids = [docs[k].id for k in ("q1", "q2", "q3")]
    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "chat_query_filters_enabled", False)

    off = await quality.narrow_by_query_filters(_ctx(world, "the docx files", ids), db_session)
    assert off is None

    monkeypatch.setattr(settings, "chat_query_filters_enabled", True)
    applied = _counter("query_filters", "applied")
    skipped = _counter("query_filters", "skipped")

    assert await quality.narrow_by_query_filters(_ctx(world, QUESTION, ids), db_session) is None
    by_type = await quality.narrow_by_query_filters(_ctx(world, "the docx files", ids), db_session)
    assert by_type == [docs["q1"].id]
    effective = await quality.narrow_by_query_filters(
        _ctx(world, "documents from 2023", ids), db_session
    )
    assert effective == [docs["q1"].id]
    since = await quality.narrow_by_query_filters(
        _ctx(world, "documents since 2020", ids), db_session
    )
    assert since == [docs["q1"].id]
    before = await quality.narrow_by_query_filters(
        _ctx(world, "documents before 2020", ids), db_session
    )
    assert sorted(before or []) == sorted([docs["q2"].id, docs["q3"].id])
    # No document matches: the scope is searched unchanged (no false not-found).
    none = await quality.narrow_by_query_filters(_ctx(world, "the txt files", ids), db_session)
    assert none is None
    # Every document matches: nothing to narrow.
    every = await quality.narrow_by_query_filters(
        _ctx(world, "documents since 2000", ids), db_session
    )
    assert every is None
    assert _counter("query_filters", "applied") == applied + 4
    assert _counter("query_filters", "skipped") == skipped + 2


async def test_query_filters_use_the_creation_date_without_an_effective_date(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "chat_query_filters_enabled", True)
    world = await make_world(
        db_session, monkeypatch, docs=[SeedDoc("c1", TEXT, 0.9), SeedDoc("c2", TEXT, 0.8)]
    )
    docs = await _documents(db_session, world)
    docs["c1"].effective_date = None
    docs["c1"].created_at = datetime(2022, 5, 5, tzinfo=UTC)
    docs["c2"].effective_date = None
    docs["c2"].created_at = datetime(2024, 5, 5, tzinfo=UTC)
    await db_session.commit()
    ids = [docs["c1"].id, docs["c2"].id]

    got = await quality.narrow_by_query_filters(_ctx(world, "files from 2022", ids), db_session)
    assert got == [docs["c1"].id]
    ranged = await quality.narrow_by_query_filters(
        _ctx(world, "files between 2023 and 2025", ids), db_session
    )
    assert ranged == [docs["c2"].id]


@pytest.mark.isolation
async def test_query_filters_never_leave_the_scope_or_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "chat_query_filters_enabled", True)
    world = await make_world(
        db_session, monkeypatch, docs=[SeedDoc("i1", TEXT, 0.9), SeedDoc("i2", TEXT, 0.8)]
    )
    other = await make_world(db_session, monkeypatch, docs=[SeedDoc("o1", TEXT, 0.9)])
    docs = await _documents(db_session, world)
    foreign = (await _documents(db_session, other))["o1"]
    docs["i1"].file_type = "txt"
    docs["i2"].file_type = "pdf"
    foreign.file_type = "txt"
    await db_session.commit()

    # A foreign id in the requested scope is not matched for this organization.
    scoped = await quality.narrow_by_query_filters(
        _ctx(world, "the txt files", [docs["i1"].id, docs["i2"].id, foreign.id]), db_session
    )
    assert scoped == [docs["i1"].id]
    # Without a scope the match is the organization's indexed documents only.
    unscoped = await quality.narrow_by_query_filters(_ctx(world, "the txt files", None), db_session)
    assert unscoped == [docs["i1"].id]
    # An unscoped filter matching every indexed document is not applied.
    docs["i2"].file_type = "txt"
    await db_session.commit()
    assert (
        await quality.narrow_by_query_filters(_ctx(world, "the txt files", None), db_session)
        is None
    )
    docs["i2"].file_type = "pdf"
    await db_session.commit()
    # An unscoped match that is too wide is not applied.
    monkeypatch.setattr(quality, "MAX_NARROWED_DOCUMENTS", 0)
    assert (
        await quality.narrow_by_query_filters(_ctx(world, "the txt files", None), db_session)
        is None
    )


async def test_collapse_duplicate_chunks_by_hash_within_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(
        db_session,
        monkeypatch,
        docs=[SeedDoc("d1", TEXT, 0.9), SeedDoc("d2", TEXT, 0.8), SeedDoc("d3", TEXT, 0.7)],
    )
    other = await make_world(db_session, monkeypatch, docs=[SeedDoc("d9", TEXT, 0.9)])
    chunk_ids = {k: v[1] for k, v in world.seeded.items()}
    foreign_chunk = other.seeded["d9"][1]
    for key, digest in (("d1", "same"), ("d2", "same"), ("d3", None)):
        row = (
            await db_session.execute(
                select(DocumentChunk).where(DocumentChunk.id == chunk_ids[key])
            )
        ).scalar_one()
        row.chunk_hash = digest
    foreign_row = (
        await db_session.execute(select(DocumentChunk).where(DocumentChunk.id == foreign_chunk))
    ).scalar_one()
    foreign_row.chunk_hash = "same"
    await db_session.commit()
    chunks = [
        _chunk(0.5, chunk_ids["d1"]),
        _chunk(0.8, chunk_ids["d2"]),
        _chunk(0.4, chunk_ids["d3"]),
    ]
    foreign = _chunk(0.99, foreign_chunk)
    ctx = _ctx(world, QUESTION, None)

    monkeypatch.setattr(settings, "chat_near_duplicate_collapse_enabled", False)
    assert await quality.collapse_duplicate_chunks(ctx, db_session, chunks) == chunks

    monkeypatch.setattr(settings, "metrics_enabled", True)
    monkeypatch.setattr(settings, "chat_near_duplicate_collapse_enabled", True)
    assert await quality.collapse_duplicate_chunks(ctx, db_session, chunks[:1]) == chunks[:1]
    before = _counter("near_duplicates", "collapsed")
    kept = await quality.collapse_duplicate_chunks(ctx, db_session, chunks)
    assert kept == [chunks[1], chunks[2]]
    assert _counter("near_duplicates", "collapsed") == before + 1
    # A chunk of another organization is not looked up, so its hash never collapses ours.
    assert await quality.collapse_duplicate_chunks(ctx, db_session, [chunks[0], foreign]) == [
        chunks[0],
        foreign,
    ]


async def test_pipeline_searches_the_narrowed_documents_and_keys_the_cache_on_them(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_query_filters_enabled", True)
    monkeypatch.setattr(settings, "chat_near_duplicate_collapse_enabled", True)
    monkeypatch.setattr(settings, "chat_answer_cache_enabled", False)
    world = await make_world(
        db_session, monkeypatch, docs=[SeedDoc("p1", TEXT, 0.92), SeedDoc("p2", TEXT, 0.9)]
    )
    docs = await _documents(db_session, world)
    docs["p1"].file_type = "docx"
    await db_session.commit()

    plain = await run_pipeline(db_session, world.principal)
    filtered_question = f"{QUESTION} Use only the docx files."
    filtered = await run_pipeline(db_session, world.principal, question=filtered_question)
    again = await run_pipeline(db_session, world.principal, question=filtered_question)

    client: Any = qdrant_module.qdrant_client
    filter_text = repr(client.calls[-1]["query_filter"])
    assert str(docs["p1"].id) in filter_text and str(docs["p2"].id) not in filter_text
    assert plain.cache.retrieval_hit is False and filtered.cache.retrieval_hit is False
    assert again.cache.retrieval_hit is True


def test_retrieval_quality_metric_is_off_with_metrics_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.metrics import record_chat_retrieval_quality

    monkeypatch.setattr(settings, "metrics_enabled", False)
    before = _counter("query_filters", "applied")
    record_chat_retrieval_quality("query_filters", "applied")
    assert _counter("query_filters", "applied") == before
    monkeypatch.setattr(settings, "metrics_enabled", True)
    record_chat_retrieval_quality("query_filters", "applied", 0)
    assert _counter("query_filters", "applied") == before

    class Broken:
        def labels(self, **_: Any) -> Any:
            raise RuntimeError("x")

    monkeypatch.setattr("app.core.metrics.CHAT_RETRIEVAL_QUALITY_TOTAL", Broken())
    record_chat_retrieval_quality("query_filters", "applied")
