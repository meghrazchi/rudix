#!/usr/bin/env python3
"""Offline benchmark of the way from a question to its answer.

    PYTHONPATH=. python scripts/question_path_benchmark.py quality [--unseen]
    PYTHONPATH=. python scripts/question_path_benchmark.py clock [--repeat 9] [--steps]

``quality`` asks hard questions about generated files and looks which passages reach the
prompt. ``clock`` gives every outside call a fixed time and measures the wait for the first
word and for the answer. The real chat pipeline runs on a throwaway SQLite database; no
network, no provider, no model (docs/12_EVALUATION_AND_MONITORING.md).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import tempfile
from pathlib import Path

import structlog

from scripts.export_openapi import prepare_environment


async def _quality(unseen: bool, sees_codes: bool, hybrid: bool, rerank: bool) -> None:
    from app.core.config import settings
    from scripts.graph_relations.world import database
    from scripts.question_path.corpus import DEVELOPMENT, build
    from scripts.question_path.measure import ask, quality
    from scripts.question_path.unseen import UNSEEN
    from scripts.question_path.world import Delays, count_statements, load

    settings.feature_enable_hybrid_retrieval = hybrid
    corpus = build(UNSEEN if unseen else DEVELOPMENT)
    with tempfile.TemporaryDirectory() as folder:
        async with database(Path(folder) / "bench.db") as factory:
            world = await load(factory, corpus, delays=Delays(), sees_codes=sees_codes)
            count_statements(world, factory.kw["bind"], 0.0)
            runs = [await ask(world, asked, rerank=rerank) for asked in corpus.questions]
            scores = quality(world, runs)
    print(
        f"\n{len(corpus.docs)} files, {len(world.chunks)} passages; embedding stand-in"
        f" {'sees' if sees_codes else 'does not see'} codes; hybrid {hybrid}; rerank {rerank}"
    )
    print(f"{'':16}count complete   mrr  passages  refused  outdated  tokens  queries  foreign")
    for kind, q in scores.items():
        print(
            f"{kind:16}{q.count:5}{q.complete:9.2f}{q.mrr:6.2f}{q.passages:10.1f}{q.refused:9.2f}"
            f"{q.outdated:10.2f}{q.prompt_tokens:8.0f}{q.statements:9.1f}{q.foreign:9}"
        )


async def _clock(repeat: int, steps: bool, hybrid: bool, enforces_cap: bool) -> None:
    from app.core.config import settings
    from scripts.graph_relations.world import database
    from scripts.question_path.corpus import DEVELOPMENT, build
    from scripts.question_path.measure import ask, median_ms
    from scripts.question_path.world import REALISTIC, count_statements, load

    settings.feature_enable_hybrid_retrieval = hybrid
    corpus = build(DEVELOPMENT)
    kinds = ("code of a file", "plain question")
    asked = [next(q for q in corpus.questions if q.kind == kind) for kind in kinds]
    with tempfile.TemporaryDirectory() as folder:
        async with database(Path(folder) / "bench.db") as factory:
            world = await load(factory, corpus, delays=REALISTIC, enforces_cap=enforces_cap)
            count_statements(world, factory.kw["bind"], REALISTIC.statement)
            for question in asked:
                first = await ask(world, question)
                runs = [await ask(world, question) for _ in range(repeat)]
                print(
                    f"{question.kind:16} hybrid {hybrid!s:5} cap {enforces_cap!s:5} first word"
                    f" {median_ms([r.clock.first_text for r in runs]):5.0f} ms, answer complete"
                    f" {median_ms([r.clock.final for r in runs]):5.0f} ms, stored"
                    f" {median_ms([r.seconds for r in runs]):5.0f} ms, queries"
                    f" {runs[-1].clock.statements_before_text}/{runs[-1].statements}, prompt tokens"
                    f" {runs[-1].prompt_tokens}; first question of the process"
                    f" {median_ms([first.clock.first_text]):.0f} ms"
                )
                if steps:
                    for name, at in runs[-1].clock.steps:
                        if name != "generation.delta":
                            print(f"    {1000 * at:6.0f}  {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="From a question to its answer (offline)")
    parser.add_argument("what", choices=("quality", "clock"))
    parser.add_argument("--unseen", action="store_true", help="the questions kept for the end")
    parser.add_argument("--repeat", type=int, default=9)
    parser.add_argument("--steps", action="store_true", help="when each step of one run ended")
    parser.add_argument("--hybrid", action="store_true")
    args = parser.parse_args(argv)
    prepare_environment()
    logging.disable(logging.CRITICAL)
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(logging.CRITICAL))
    if args.what == "clock":
        for enforces_cap in (True, False):
            asyncio.run(_clock(args.repeat, args.steps, args.hybrid, enforces_cap))
        return 0
    for sees_codes in (True, False):
        for rerank in (True, False):
            asyncio.run(_quality(args.unseen, sees_codes, args.hybrid, rerank))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
