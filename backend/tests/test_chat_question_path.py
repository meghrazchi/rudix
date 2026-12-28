"""From a question to the passages of the prompt: codes, replaced files, access, isolation.

Runs the real chat pipeline of the benchmark (``scripts/question_path``) on SQLite with
stand-ins that see no codes, so only the literal search can tell them apart.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.deps import default_deps
from app.application.chat.pipeline.stages import _evidence, _replaced_files
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.ai.providers.factory import default_provider_factory
from app.domains.chat.services.rerank_output_cap import OutputCapMemory
from app.models.document import Document
from scripts import question_path_benchmark
from scripts.graph_relations.world import database
from scripts.question_path import corpus as corpus_module
from scripts.question_path.corpus import DEVELOPMENT, Asked, Corpus, OrgDoc, build
from scripts.question_path.measure import ask, quality
from scripts.question_path.world import Delays, World, load
from scripts.rag_precision.corpus import Page

MakeWorld = Callable[..., Awaitable[World]]


@pytest.fixture
def keep_globals(monkeypatch: pytest.MonkeyPatch) -> None:
    """The benchmark puts its stand-ins into the shared services: put the old ones back."""
    retrieval = default_deps.query_retrieval_service
    monkeypatch.setattr(settings, "qdrant_vector_size", settings.qdrant_vector_size)
    monkeypatch.setattr(settings, "feature_enable_hybrid_retrieval", False)
    monkeypatch.setattr(retrieval, "_embedding_provider", retrieval._embedding_provider)
    monkeypatch.setattr(retrieval, "vector_size", retrieval.vector_size)
    keywords = default_deps.keyword_retrieval_service
    monkeypatch.setattr(default_deps, "keyword_retrieval_service", keywords)
    monkeypatch.setattr(default_deps.llm_service, "_provider", default_deps.llm_service._provider)
    monkeypatch.setattr(default_provider_factory, "_chat_providers", {})
    # A client that another test left behind would be asked instead of the stand-in.
    monkeypatch.setattr(qdrant_module, "qdrant_client", None)
    monkeypatch.setattr(
        qdrant_module, "get_async_search_client", qdrant_module.get_async_search_client
    )
    monkeypatch.setattr(default_deps.rerank_service, "_output_cap_memory", OutputCapMemory())


@pytest.fixture
async def make_world(keep_globals: None, tmp_path: Path) -> AsyncIterator[MakeWorld]:
    async with AsyncExitStack() as stack:

        async def make(docs: list[OrgDoc], **options: Any) -> World:
            factory = await stack.enter_async_context(database(tmp_path / f"{uuid4()}.db"))
            return await load(
                factory, Corpus(docs=docs), delays=Delays(), sees_codes=False, **options
            )

        yield make


def _doc(name: str, text: str, **options: Any) -> OrgDoc:
    return OrgDoc("test", "en", name, "pdf", [Page(1, text)], **options)


def _files(run: Any) -> list[str]:
    return [chunk.filename for chunk in run.context.retrieval.selected_chunks]


def _errors(count: int = 30, **options: Any) -> list[OrgDoc]:
    return [
        _doc(f"error-{n}.pdf", f"Error E-{4100 + n}: the pump stops for {n} minutes.", **options)
        for n in range(count)
    ]


QUESTION = Asked("test", "How long does the pump stop with error E-4127?")


async def test_a_code_finds_its_passage_first(
    make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(_errors())
    assert _files(await ask(world, QUESTION))[0] == "error-27.pdf"
    assert _files(await ask(world, QUESTION, rerank=False))[0] == "error-27.pdf"
    monkeypatch.setattr(settings, "chat_code_search_enabled", False)
    assert "error-27.pdf" not in _files(await ask(world, QUESTION, rerank=False))


async def test_a_code_search_with_hybrid_retrieval_counts_each_hit_once(
    make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_hybrid_retrieval", True)
    world = await make_world(_errors())
    run = await ask(world, Asked("test", "E-4127 pump error"), rerank=False)
    assert _files(run)[0] == "error-27.pdf" and len(set(_files(run))) == len(_files(run))
    assert run.context.retrieval.hybrid_retrieval_enabled


async def test_a_code_of_another_organization_is_never_found(make_world: MakeWorld) -> None:
    foreign = _doc("foreign.pdf", "Error E-4999: the pump stops for 99 minutes.", org=1)
    world = await make_world([*_errors(5), foreign])
    run = await ask(world, Asked("test", "What does error E-4999 mean for the pump?"))
    assert run.context.retrieval.parallel_result is not None
    assert run.context.retrieval.parallel_result.code_candidates == []
    assert "foreign.pdf" not in _files(run)


async def test_a_code_outside_the_chosen_documents_is_not_found(make_world: MakeWorld) -> None:
    docs = _errors()
    world = await make_world(docs)
    run = await ask(world, QUESTION, document_ids=[str(docs[3].id), str(docs[4].id)])
    assert set(_files(run)) == {"error-3.pdf", "error-4.pdf"}


def _policies(*, linked: bool, current: str | None) -> list[OrgDoc]:
    old = [
        _doc(f"policy-{n}.pdf", f"Travel policy: the daily allowance is {n} EUR.", deprecated=True)
        for n in range(20, 45)
    ]
    if current is None:
        return old
    new = _doc("policy-55.pdf", current)
    if linked:
        for document, following in zip(old, [*old[1:], new], strict=True):
            document.replaced_by = following.id
    return [*old, new]


POLICY = Asked("test", "Travel policy: what is the daily allowance?")
NEAR = "Travel policy: the daily allowance is 55 EUR."
FAR = "Since January every colleague gets a daily amount of 55 EUR when away from the office."


@pytest.mark.parametrize(("text", "linked"), [(NEAR, False), (FAR, True)])
async def test_the_current_file_is_found_behind_its_replaced_versions(
    make_world: MakeWorld, text: str, linked: bool
) -> None:
    world = await make_world(_policies(linked=linked, current=text))
    run = await ask(world, POLICY)
    assert _files(run) == ["policy-55.pdf"]
    assert not run.context.retrieval.freshness_all_excluded_fallback


@pytest.mark.parametrize("current", [None, "The canteen opens at noon."])
async def test_without_a_current_file_the_old_ones_stay_with_their_warning(
    make_world: MakeWorld, current: str | None
) -> None:
    world = await make_world(_policies(linked=False, current=current))
    run = await ask(world, POLICY)
    assert "policy-55.pdf" not in _files(run) and len(_files(run)) == 5
    assert run.context.retrieval.freshness_all_excluded_fallback


async def test_the_second_search_stays_in_the_chosen_documents(make_world: MakeWorld) -> None:
    docs = _policies(linked=True, current=NEAR)
    world = await make_world(docs)
    run = await ask(world, POLICY, document_ids=[str(doc.id) for doc in docs[:-1]])
    assert "policy-55.pdf" not in _files(run)
    assert run.context.retrieval.freshness_all_excluded_fallback


async def test_a_restricted_current_file_never_reaches_the_model(make_world: MakeWorld) -> None:
    docs = _policies(linked=True, current=NEAR)
    world = await make_world(docs)
    async with world.factory() as session:
        await session.execute(
            update(Document).where(Document.id == docs[-1].id).values(restricted_from_ai=True)
        )
        await session.commit()
    run = await ask(world, POLICY)
    assert "policy-55.pdf" not in _files(run) and len(_files(run)) == 5


async def test_the_second_search_drops_what_the_user_may_not_cite(
    make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def none(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(_replaced_files, "filter_chunks_by_cite_access", none)
    world = await make_world(_policies(linked=True, current=NEAR))
    run = await ask(world, POLICY)
    assert "policy-55.pdf" not in _files(run) and len(_files(run)) == 5


async def test_a_failed_second_search_keeps_the_first_result(
    make_world: MakeWorld, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[dict[str, Any]] = []

    async def fail(*_args: Any) -> Any:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(_replaced_files, "_search", fail)
    monkeypatch.setattr(_replaced_files, "log_query_event", lambda **event: events.append(event))
    world = await make_world(_policies(linked=True, current=NEAR))
    run = await ask(world, POLICY)
    assert len(_files(run)) == 5 and run.context.retrieval.freshness_all_excluded_fallback
    assert [event["error"] for event in events] == ["RuntimeError"]
    assert "secret" not in str(events)


async def test_the_new_file_ranks_among_the_code_hits(make_world: MakeWorld) -> None:
    """With fused scores the chunks of the second search get a score on the same scale."""
    policies = _policies(linked=True, current="Travel policy TP-1001: the allowance is 55 EUR.")
    policies[0] = _doc("policy-20.pdf", "Travel policy TP-1001: 20 EUR.", deprecated=True)
    world = await make_world(policies)
    run = await ask(world, Asked("test", "Travel policy TP-1001: what is the allowance?"))
    assert _files(run) == ["policy-55.pdf"]
    chunks = run.context.retrieval.retrieved_chunks
    assert all(chunk.hybrid_score is not None for chunk in chunks)


async def test_a_cached_retrieval_embeds_the_question_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The retrieval cache keeps no vector, so the embedder (with its own cache) gives it."""
    asked: list[Any] = []

    async def embed(query: str) -> tuple[list[float], int]:
        asked.append(query)
        return [0.5], 1

    async def candidates(**kwargs: Any) -> list[Any]:
        asked.append(kwargs["query_vector"])
        return []

    monkeypatch.setattr(_replaced_files, "build_query_embedder", lambda _ctx: embed)
    ctx: Any = SimpleNamespace(
        retrieval=SimpleNamespace(
            parallel_result=None,
            retrieval_queries=["q"],
            search_document_ids=None,
            retrieval_top_k=5,
        ),
        deps=SimpleNamespace(
            query_retrieval_service=SimpleNamespace(aretrieve_candidates=candidates)
        ),
        request=SimpleNamespace(organization_id=uuid4()),
    )
    assert await _replaced_files._search(ctx, {"a"}) == []
    assert asked == ["q", [0.5]]


def test_the_link_from_version_to_version_ends_in_a_circle() -> None:
    first, second = uuid4(), uuid4()

    def trust(successor: UUID | None) -> Any:
        return SimpleNamespace(superseded_by_document_id=successor)

    found: Any = [SimpleNamespace(document_id=first)]
    links: Any = {str(first): trust(second), str(second): trust(first)}
    assert _replaced_files._successors(found, links) == {str(first), str(second)}
    assert _replaced_files._successors(found, {str(first): trust(None)}) == set()
    assert _replaced_files._successors(found, {}) == set()


async def test_the_first_question_only_pays_for_the_cut_rerank(make_world: MakeWorld) -> None:
    world = await make_world(_errors())
    first = await ask(world, QUESTION)
    calls = world.model.rerank_calls
    second = await ask(world, QUESTION)
    assert calls > 0 and world.model.rerank_calls == calls
    assert _files(first) == _files(second)

    free = await make_world(_errors(), enforces_cap=False)
    for _ in range(2):
        before = free.model.rerank_calls
        context: ChatContext = (await ask(free, QUESTION)).context
        assert free.model.rerank_calls > before
        assert context.retrieval.rerank_result is not None
        assert not context.retrieval.rerank_result.diagnostics.fallback_used


async def test_the_hard_questions_find_their_passages(keep_globals: None, tmp_path: Path) -> None:
    """The guard of the benchmark: every kind of question, with embeddings blind to codes."""
    corpus = build(DEVELOPMENT)
    kinds = {question.kind: question for question in corpus.questions}
    async with database(tmp_path / "bench.db") as factory:
        world = await load(factory, corpus, delays=Delays(), sees_codes=False)
        scores = quality(world, [await ask(world, question) for question in kinds.values()])
    assert scores["all answerable"].complete == 1.0
    assert scores["all answerable"].outdated == 0
    assert all(score.foreign == 0 for score in scores.values())


def test_the_benchmark_command_prints_both_reports(
    keep_globals: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    small = build(DEVELOPMENT)
    small.questions = [
        next(q for q in small.questions if q.kind == kind)
        for kind in ("code of a file", "plain question")
    ]
    monkeypatch.setattr(corpus_module, "build", lambda _words: small)
    monkeypatch.setattr("scripts.question_path.world.REALISTIC", Delays())
    monkeypatch.setattr(question_path_benchmark, "prepare_environment", lambda: None)
    monkeypatch.setattr(question_path_benchmark, "logging", SimpleNamespace(
        disable=lambda _level: None, CRITICAL=50))  # fmt: skip
    monkeypatch.setattr(question_path_benchmark, "structlog", SimpleNamespace(
        configure=lambda **_kw: None, make_filtering_bound_logger=lambda _level: None))  # fmt: skip
    assert question_path_benchmark.main(["quality"]) == 0
    assert question_path_benchmark.main(["clock", "--repeat", "1", "--steps"]) == 0
    printed = capsys.readouterr().out
    assert "all answerable" in printed and "first word" in printed and "generation.final" in printed


@pytest.mark.parametrize(("boost", "exclude"), [(True, False), (False, False), (False, True)])
async def test_the_profile_decides_about_replaced_files(
    make_world: MakeWorld, boost: bool, exclude: bool
) -> None:
    world = await make_world(_policies(linked=True, current=FAR))
    context = (await ask(world, POLICY, rerank=False)).context
    ret = context.retrieval
    ret.retrieved_chunks = [replace(c, similarity_score=0.5) for c in ret.retrieved_chunks]
    ret.freshness_excluded_count = ret.freshness_boosted_count = 0
    context.config.rag_profile = SimpleNamespace(  # type: ignore[assignment]
        config={
            "exclude_deprecated_docs": exclude,
            "exclude_expired_docs": False,
            "freshness_boost_enabled": boost,
            "stale_threshold_days": 30,
        }
    )
    rules = _evidence.FreshnessRules(boost, exclude, False, 30)
    assert _evidence.freshness_rules(context) == rules
    async with world.factory() as session:
        await _evidence.apply_freshness(context, session)
    assert ret.freshness_excluded_count == 0  # only the current file was left
    assert ret.freshness_filter_enabled is (boost or exclude)
