#!/usr/bin/env python3
"""Offline benchmark of the relations between files, and of their use in the chat context.

    PYTHONPATH=. python scripts/graph_relations_benchmark.py [--seed N] [--errors] [--languages en de]

Generated documents with known relations, two organizations, six languages. No network, no
provider, no Neo4j, no model: a hashed bag of words stands in for the embedding model, so
the numbers compare configurations and are not production recall (docs/21).
"""

from __future__ import annotations

import argparse
import asyncio
import tempfile
from pathlib import Path
from time import perf_counter

from scripts.export_openapi import prepare_environment


async def _run(seed: int, show_errors: bool, languages: list[str] | None) -> int:
    from app.domains.graph.services.relation_builders import metadata_relation_service
    from scripts.graph_relations.context import relation_context, stored_edges, unreadable_shown
    from scripts.graph_relations.corpus import build_corpus
    from scripts.graph_relations.evaluate import (
        answer_scores,
        cross_organization,
        relation_scores,
        wrong_edges,
    )
    from scripts.graph_relations.world import database, ingest

    corpus = build_corpus(seed, languages) if languages else build_corpus(seed)
    service = metadata_relation_service()
    with tempfile.TemporaryDirectory() as folder:
        async with database(Path(folder) / "bench.db") as factory:
            started = perf_counter()
            world, again = await ingest(factory, corpus, service.sync_document)
            seconds = perf_counter() - started
            edges = await stored_edges(factory, world)
            print(
                f"{len(corpus.docs)} documents, {len(world.chunks)} chunks, {len(edges)} relations,"
                f" {again} syncs repeated, {1000 * seconds / len(corpus.docs):.0f} ms per document"
            )
            crossing = cross_organization(edges)
            leaked = await unreadable_shown(factory, world)
            print(f"relations between organizations: {crossing}, unreadable shown: {leaked}")
            for name, score in relation_scores(corpus, edges).items():
                found = f"recall {score.found}/{score.total}"
                right = f"precision {score.correct}/{score.emitted}"
                print(f"  {name:18}{found if score.total else right}")
            if show_errors:
                print(*wrong_edges(corpus, edges), sep="\n")
            with_relations = relation_context(factory, world)
            for name, expand in (("without", None), ("with relations", with_relations)):
                scores = await answer_scores(corpus, world, expand)
                print(
                    f"{name}: mrr {scores.mrr:.3f}, tokens {scores.tokens:.0f}"
                    f" (largest {scores.max_tokens})"
                )
                for kind, hit in scores.hit.items():
                    stale = scores.outdated.get(kind)
                    print(
                        f"  {kind:18}right document {hit:.2f}  all documents"
                        f" {scores.complete[kind]:.2f}"
                        + ("" if stale is None else f"  outdated first {stale:.2f}")
                    )
    return 1 if crossing or leaked else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Relations between files (offline benchmark)")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--errors", action="store_true", help="list the wrong relations")
    parser.add_argument("--languages", nargs="+", help="only these, for example: en de")
    args = parser.parse_args(argv)
    prepare_environment()
    return asyncio.run(_run(args.seed, args.errors, args.languages))


if __name__ == "__main__":
    raise SystemExit(main())
