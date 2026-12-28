#!/usr/bin/env python3
"""Offline benchmark of chunking, embedded text, and retrieval on generated documents.

    PYTHONPATH=. python scripts/rag_precision_benchmark.py [--products N] [--by-kind]

Compares the earlier default (token windows of 700) with the current settings. No network, no
provider, no model: a hashed bag of words stands in for the embedding model, so the numbers
compare configurations and are not production recall (docs/12_EVALUATION_AND_MONITORING.md).
"""

from __future__ import annotations

import argparse
import asyncio

from scripts.export_openapi import prepare_environment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Chunking and retrieval benchmark (offline)")
    parser.add_argument("--products", type=int, default=6, choices=range(1, 7))
    parser.add_argument("--by-kind", action="store_true", help="recall per document kind")
    args = parser.parse_args(argv)
    prepare_environment()

    from app.core.config import settings
    from scripts.rag_precision.corpus import build_corpus
    from scripts.rag_precision.evaluate import Config, evaluate
    from scripts.rag_precision.search import HashEmbedder

    current = (settings.chunking_strategy, settings.chunk_size_tokens)
    overlap = settings.chunk_overlap_tokens
    configs = [
        Config("token windows 700/120", "token_recursive", 700, 120, whole_table_chunk=True),
        Config("current, no header", *current, overlap),
        Config("current", *current, overlap, header=True),
        Config("current, hybrid", *current, overlap, header=True, search="hybrid"),
        Config("current, any word", *current, overlap, header=True, search="hybrid_relaxed"),
    ]
    docs = build_corpus(args.products)
    print(f"{len(docs)} documents, {sum(len(doc.questions) for doc in docs)} questions, top 5")
    print(f"{'':24}chunks  whole     @1     @3     @5    mrr  tokens  broken   page")
    for config in configs:
        scores = asyncio.run(evaluate(config, docs, HashEmbedder()))
        recall = "  ".join(f"{value:.3f}" for value in scores.recall.values())
        print(
            f"{config.name:24}{scores.chunks:6}  {scores.whole:.3f}  {recall}  {scores.mrr:.3f}"
            f"  {scores.context_tokens:6.0f}  {scores.broken:6.3f}  {scores.page:.3f}"
        )
        if args.by_kind:
            print("   ", {kind: round(value, 2) for kind, value in scores.by_kind.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
