"""Scores of the relation benchmark: relations against the truth, and answers' context."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from app.domains.chat.services.hybrid_retrieval_service import merge_with_rrf
from app.domains.chat.services.keyword_retrieval_service import KeywordRetrievedCandidate
from app.domains.chat.services.query_retrieval_service import RetrievedCandidate
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.documents.services.embedding_input import embedding_text
from scripts.graph_relations.corpus import Corpus, Question
from scripts.graph_relations.world import Chunk, World
from scripts.rag_precision.search import HashEmbedder, KeywordIndex

POOL, TOP_K = 20, 5

# Relation types that count as finding a pair of each kind of the truth.
ACCEPTED: dict[str, frozenset[str]] = {
    "version": frozenset({"VERSION_OF", "SUPERSEDES"}),
    "replacement": frozenset({"VERSION_OF", "SUPERSEDES"}),
    "duplicate": frozenset({"DUPLICATE_OF"}),
    "reference": frozenset({"REFERENCES"}),
    "plain reference": frozenset({"REFERENCES"}),
    "prose reference": frozenset({"REFERENCES"}),
    "amendment": frozenset({"AMENDS", "REFERENCES"}),
    "ticket link": frozenset({"REFERENCES"}),
    "part of": frozenset({"PART_OF"}),
    "same number": frozenset({"SHARES_IDENTIFIER"}),
}

# Found in either direction: a copy uploaded first is the original of the other.
UNDIRECTED = frozenset({"SHARES_IDENTIFIER", "DUPLICATE_OF"})

Expand = Callable[[Question, list[RetrievedChunk], list[RetrievedChunk]], Awaitable[Any]]


@dataclass(frozen=True)
class Edge:
    kind: str
    start: str
    end: str


@dataclass(frozen=True)
class KindScore:
    found: int
    total: int
    correct: int
    emitted: int

    @property
    def recall(self) -> float:
        return self.found / self.total if self.total else 1.0

    @property
    def precision(self) -> float:
        return self.correct / self.emitted if self.emitted else 1.0


def relation_scores(corpus: Corpus, edges: Iterable[Edge]) -> dict[str, KindScore]:
    """Recall per kind of the truth, precision per relation type (keyed ``kind``/type).

    Exact copies count as one document: the one uploaded first is the original, whatever
    its name is. A second relation to the other copy is an error, not a second hit.
    """
    originals = {doc.key: doc.copy_of or doc.key for doc in corpus.docs}

    def plain(name: str, start: str, end: str) -> tuple[str, str]:
        if name == "DUPLICATE_OF":
            return min(start, end), max(start, end)
        pair = (originals[start], originals[end])
        return (min(pair), max(pair)) if name in UNDIRECTED else pair

    emitted: dict[str, list[tuple[str, str]]] = {}
    for edge in edges:
        emitted.setdefault(edge.kind, []).append(plain(edge.kind, edge.start, edge.end))
    truth: dict[str, set[tuple[str, str]]] = {name: set() for name in emitted}
    scores: dict[str, KindScore] = {}
    for kind, pairs in corpus.truth.items():
        found = 0
        for start, end in pairs:
            wanted = {name: plain(name, start, end) for name in ACCEPTED[kind]}
            found += any(pair in emitted.get(name, ()) for name, pair in wanted.items())
            for name, pair in wanted.items():
                truth.setdefault(name, set()).add(pair)
        scores[kind] = KindScore(found, len(pairs), 0, 0)
    for name, found_pairs in sorted(emitted.items()):
        correct = len(set(found_pairs) & truth[name])
        scores[name] = KindScore(0, 0, correct, len(found_pairs))
    return scores


def wrong_edges(corpus: Corpus, edges: Iterable[Edge]) -> list[str]:
    """Relations of a type that the truth has not for the pair, with the file names."""
    names = {doc.key: doc.filename for doc in corpus.docs}
    return [
        f"{edge.kind}: {names[edge.start]} -> {names[edge.end]}"
        for edge in edges
        if relation_scores(corpus, [edge])[edge.kind].correct == 0
    ]


def cross_organization(edges: Iterable[Edge]) -> int:
    return sum(edge.start[0] != edge.end[0] for edge in edges)


@dataclass
class AnswerScores:
    """Shares per question kind; ``tokens`` is the mean size of the context."""

    hit: dict[str, float] = field(default_factory=dict)
    complete: dict[str, float] = field(default_factory=dict)
    outdated: dict[str, float] = field(default_factory=dict)
    mrr: float = 0.0
    tokens: float = 0.0
    max_tokens: int = 0


class Search:
    """The hybrid search of the benchmark of ``rag_precision`` over one organization."""

    def __init__(self, chunks: Sequence[Chunk]) -> None:
        self.chunks = list(chunks)
        self._embed = HashEmbedder()
        self._vectors = self._embed(
            [
                embedding_text(_Embedded(chunk.text), filename=chunk.doc.filename)
                for chunk in self.chunks
            ],
            "passage",
        )
        self._keywords = KeywordIndex([chunk.text for chunk in self.chunks])
        self._at = {chunk.id: number for number, chunk in enumerate(self.chunks)}

    def pool(self, question: str) -> list[RetrievedChunk]:
        query = self._embed([question], "query")[0]
        scores = self._vectors @ query
        near = [int(i) for i in (-scores).argsort(kind="stable")[:POOL]]
        words = self._keywords.rank(question, POOL, relaxed=True)
        merged = merge_with_rrf(
            vector_candidates=[
                RetrievedCandidate(**self._common(i), similarity_score=float(scores[i]))
                for i in near
            ],
            keyword_candidates=[
                KeywordRetrievedCandidate(
                    **self._common(i), keyword_score=1.0, exact_match_hit=False
                )
                for i in words
            ],
            vector_weight=0.7,
            rrf_k=60,
            exact_match_boost=1.5,
            exact_match_tokens=[],
        )
        return [self.chunk(self._at[candidate.chunk_id], candidate) for candidate in merged]

    def inside(self, question: str, document_ids: set[str], per_document: int) -> list[Any]:
        """Best keyword matches inside the given documents."""
        taken: dict[str, int] = {}
        found = []
        for index in self._keywords.rank(question, len(self.chunks), relaxed=True):
            document = str(self._common(index)["document_id"])
            if document in document_ids and taken.get(document, 0) < per_document:
                taken[document] = taken.get(document, 0) + 1
                found.append(self.chunk(index))
        return found

    def first_chunks(self, document_ids: set[str]) -> list[RetrievedChunk]:
        return [
            self.chunk(index)
            for index, chunk in enumerate(self.chunks)
            if chunk.index == 0 and str(self._common(index)["document_id"]) in document_ids
        ]

    def chunk(self, index: int, candidate: Any = None) -> RetrievedChunk:
        return RetrievedChunk(
            **{k: v for k, v in self._common(index).items() if k != "section_path"},
            similarity_score=getattr(candidate, "similarity_score", 0.0) or 0.0,
            hybrid_score=getattr(candidate, "hybrid_score", None),
        )

    def _common(self, index: int) -> dict[str, Any]:
        chunk = self.chunks[index]
        return {
            "document_id": self.documents[chunk.doc.key],
            "chunk_id": chunk.id,
            "filename": chunk.doc.filename,
            "page_number": 1,
            "text": chunk.text,
            "section_path": None,
        }

    documents: ClassVar[dict[str, Any]] = {}


@dataclass(frozen=True)
class _Embedded:
    text: str
    section_path: str | None = None
    chunk_type: str = "text"


async def answer_scores(corpus: Corpus, world: World, expand: Expand | None) -> AnswerScores:
    Search.documents = dict(world.ids)
    originals = {doc.key: doc.copy_of or doc.key for doc in corpus.docs}
    by_id = {chunk.id: chunk for chunk in world.chunks}
    searches = [
        Search([chunk for chunk in world.chunks if chunk.doc.org == number])
        for number in range(len(world.orgs))
    ]
    rows: dict[str, list[tuple[bool, bool, bool | None]]] = {}
    reciprocal: list[float] = []
    sizes: list[int] = []
    for question in corpus.questions:
        pool = searches[int(question.family[0])].pool(question.text)
        context = pool[:TOP_K]
        if expand is not None:
            context = await expand(question, context, pool)
        # The first chunk of a document holds its fact.
        ranks: dict[str, int] = {}
        for rank, chunk in enumerate(context, start=1):
            source = by_id[chunk.chunk_id]
            if source.index == 0:
                ranks.setdefault(originals[source.doc.key], rank)
        gold = [ranks[key] for key in question.gold if key in ranks]
        stale = [ranks[key] for key in question.outdated if key in ranks]
        misled = None
        if question.outdated:
            misled = bool(stale) and (not gold or min(stale) < min(gold))
        rows.setdefault(question.kind, []).append(
            (bool(gold), len(gold) == len(question.gold), misled)
        )
        reciprocal.append(1 / min(gold) if gold else 0.0)
        sizes.append(sum(by_id[chunk.chunk_id].tokens for chunk in context))
    result = AnswerScores(
        mrr=sum(reciprocal) / len(reciprocal), tokens=sum(sizes) / len(sizes), max_tokens=max(sizes)
    )
    for kind, found in [*rows.items(), ("all", [row for rs in rows.values() for row in rs])]:
        result.hit[kind] = sum(row[0] for row in found) / len(found)
        result.complete[kind] = sum(row[1] for row in found) / len(found)
        judged = [row[2] for row in found if row[2] is not None]
        if judged:
            result.outdated[kind] = sum(judged) / len(judged)
    return result
