"""The per-item metric record stored with a scored run item (R18-05).

Built once when the item is scored (the answer and the full question rules are at hand) and
stored as ``details.metrics_v2``; the run summary is built from these records, so it is the
same after a resume. Every value is labelled by ``method``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.domains.evaluations.metrics import METHOD_HEURISTIC, REPORT_VERSION
from app.domains.evaluations.metrics.answer import answer_metrics
from app.domains.evaluations.metrics.operations import item_operations
from app.domains.evaluations.metrics.refusal import refusal_outcome
from app.domains.evaluations.metrics.retrieval import (
    RetrievedRef,
    comparable_sources,
    retrieval_metrics,
)
from app.domains.evaluations.question_rules import (
    ExpectedSource,
    effective_behavior,
    effective_sources,
)

RECORD_KEY = "metrics_v2"


def _refs(raw: Any) -> list[RetrievedRef]:
    if not isinstance(raw, list):
        return []
    refs: list[RetrievedRef] = []
    for entry in raw:
        if not isinstance(entry, Mapping):
            continue
        document = entry.get("document_id")
        chunk = entry.get("chunk_id")
        page = entry.get("page_number")
        refs.append(
            RetrievedRef(
                document_id=str(document) if document else None,
                chunk_id=str(chunk) if chunk else None,
                page_number=page if isinstance(page, int) and not isinstance(page, bool) else None,
            )
        )
    return refs


def _texts(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [
        str(entry["text_snippet"])
        for entry in raw
        if isinstance(entry, Mapping) and entry.get("text_snippet")
    ]


def _strings(raw: Any) -> list[str]:
    return [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else []


def build_item_record(
    question: Any,
    *,
    answer: str,
    details: Mapping[str, Any],
    latency_ms: float | None,
    k: int,
    support_threshold: float,
    chunk_ids_comparable: bool = True,
) -> dict[str, Any]:
    """The record of one scored item; ``question`` carries the R18-04 rule fields."""
    sources: Sequence[ExpectedSource] = comparable_sources(
        effective_sources(question), chunk_ids_comparable=chunk_ids_comparable
    )
    not_found = bool(details.get("not_found"))
    retrieval = retrieval_metrics(_refs(details.get("retrieved_chunks")), sources, k=k)
    answers = answer_metrics(
        answer=answer,
        not_found=not_found,
        expected_answer=question.expected_answer,
        expected_answer_language=getattr(question, "expected_answer_language", None),
        required_facts=_strings(getattr(question, "required_facts", None)),
        forbidden_content=_strings(getattr(question, "forbidden_content", None)),
        sources=sources,
        citations=_refs(details.get("citations")),
        selected_texts=_texts(details.get("selected_chunks")),
        support_threshold=support_threshold,
    )
    outcome = refusal_outcome(expected_behavior=effective_behavior(question), not_found=not_found)
    record = {
        "version": REPORT_VERSION,
        "method": METHOD_HEURISTIC,
        "k": k,
        "chunk_matching": "chunk_id" if chunk_ids_comparable else "document_page",
        "retrieval": {
            "hit_rate_at_k": retrieval.hit_rate_at_k,
            "mrr": retrieval.mrr,
            "recall_at_k": retrieval.recall_at_k,
            "precision_at_k": retrieval.precision_at_k,
            "ndcg_at_k": retrieval.ndcg_at_k,
        },
        "answer": {
            "faithfulness": answers.faithfulness,
            "correctness": answers.correctness,
            "correctness_required_facts": answers.correctness_required_facts,
            "correctness_expected_answer": answers.correctness_expected_answer,
            "relevance": answers.relevance,
            "citation_precision": answers.citation_precision,
            "citation_recall": answers.citation_recall,
            "language_match": answers.language_match,
            "forbidden_content_violation": answers.forbidden_content_violation,
        },
        "answer_notes": answers.notes,
        "refusal": {"expected_refuse": outcome.expected_refuse, "refused": outcome.refused},
        "operations": item_operations(details, latency_ms=latency_ms),
    }
    if (judged := _judge_scores(details.get("judge"))) is not None:
        record["judge"] = judged
    return record


def _judge_scores(raw: Any) -> dict[str, float | None] | None:
    """R18-06: the judged scores of the item, kept beside the heuristic ones."""
    if not isinstance(raw, Mapping) or not isinstance(raw.get("metrics"), Mapping):
        return None
    return {
        str(name): block.get("score")
        for name, block in raw["metrics"].items()
        if isinstance(block, Mapping)
    }
