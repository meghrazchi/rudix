"""In-memory semantics of the GraphRAG entity reads (R14-07).

``EntityFakeGraph`` recognises the four Cypher statements ``GraphRAGRepository`` sends (full
text seed lookup, ``CONTAINS`` lookup, related-entity traversal, evidence) and evaluates them
in Python over entities, aliases, evidence chunks and entity relations.

The readable-document predicates are applied only when the Cypher carries them, so a query
that loses its predicate leaks in these tests exactly as it would in Neo4j. Lucene is
approximated by the standard analyzer's behaviour for word characters: each ``+term*``
must be a prefix of some lower-cased word of the indexed name.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from typing import Any

from app.domains.graph.repositories.graphrag_repository import (
    CONTAINS_ENTITY_LOOKUP_CYPHER,
    FULLTEXT_ENTITY_LOOKUP_CYPHER,
)

_WORD = re.compile(r"\w+", re.UNICODE)
_DEPTH = re.compile(r"\[\*1\.\.(\d+)\]")

READABLE_ENTITY = "rc.source_document_id IN $allowed_document_ids"
READABLE_ALIAS_RETURN = "a.source_document_id IN $allowed_document_ids"
READABLE_ALIAS_HIT = "node.source_document_id IN $allowed_document_ids"
READABLE_ALIAS_MATCH = "m.source_document_id IN $allowed_document_ids"
EVIDENCE_DOCUMENTS = "c.source_document_id IN $document_ids"


@dataclass
class _Result:
    records: list[dict[str, Any]]

    async def data(self) -> list[dict[str, Any]]:
        return self.records


@dataclass
class EntityFakeGraph:
    entities: dict[str, dict[str, Any]] = field(default_factory=dict)
    aliases: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    edges: list[tuple[str, str, str]] = field(default_factory=list)
    fulltext_fails: bool = False
    queries: list[str] = field(default_factory=list)

    # --- driver surface ------------------------------------------------------

    def session(self, **_: Any) -> EntityFakeGraph:
        return self

    async def __aenter__(self) -> EntityFakeGraph:
        return self

    async def __aexit__(self, *_: object) -> bool:
        return False

    async def run(self, cypher: str, **params: Any) -> _Result:
        self.queries.append(cypher)
        if cypher == FULLTEXT_ENTITY_LOOKUP_CYPHER:
            if self.fulltext_fails:
                raise RuntimeError("no such index")
            return _Result(self._fulltext(cypher, params))
        if cypher == CONTAINS_ENTITY_LOOKUP_CYPHER:
            return _Result(self._contains(cypher, params))
        if "MATCH p = (seed)" in cypher:
            return _Result(self._related(cypher, params))
        assert "-[ev:EVIDENCE_FOR]->" in cypher, cypher
        return _Result(self._evidence(cypher, params))

    # --- building ------------------------------------------------------------

    def add_entity(self, org: str, entity_id: str, name: str, entity_type: str = "Org") -> None:
        self.entities[entity_id] = {
            "organization_id": org,
            "entity_id": entity_id,
            "canonical_name": name,
            "normalized_name": name.lower(),
            "entity_type": entity_type,
        }

    def add_alias(self, org: str, owner: str, alias: str, document_id: str) -> None:
        self.aliases.append(
            {
                "organization_id": org,
                "owner": owner,
                "alias_name": alias,
                "normalized_name": alias.lower(),
                "source_document_id": document_id,
            }
        )

    def add_evidence(self, org: str, entity_id: str, document_id: str) -> None:
        self.evidence.append(
            {
                "organization_id": org,
                "entity_id": entity_id,
                "chunk_id": f"chunk-{document_id}-{entity_id}",
                "source_document_id": document_id,
                "confidence": 0.9,
            }
        )

    def relate(self, org: str, a: str, b: str) -> None:
        self.edges.append((org, a, b))

    # --- predicates ----------------------------------------------------------

    def _entity_readable(self, cypher: str, entity_id: str, params: dict[str, Any]) -> bool:
        allowed = params["allowed_document_ids"]
        if allowed is None or READABLE_ENTITY not in cypher:
            return True
        return any(
            ev["entity_id"] == entity_id
            and ev["organization_id"] == params["organization_id"]
            and ev["source_document_id"] in allowed
            for ev in self.evidence
        )

    @staticmethod
    def _alias_readable(cypher: str, marker: str, alias: dict[str, Any], params: Any) -> bool:
        allowed = params["allowed_document_ids"]
        return allowed is None or marker not in cypher or alias["source_document_id"] in allowed

    def _entity_rows(
        self, cypher: str, ranked: dict[str, float], params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        org = params["organization_id"]
        rows = []
        for entity_id, rank in ranked.items():
            entity = self.entities[entity_id]
            if params["entity_type"] is not None and entity["entity_type"] != params["entity_type"]:
                continue
            if not self._entity_readable(cypher, entity_id, params):
                continue
            aliases = sorted(
                a["alias_name"]
                for a in self.aliases
                if a["owner"] == entity_id
                and a["organization_id"] == org
                and self._alias_readable(cypher, READABLE_ALIAS_RETURN, a, params)
            )
            rows.append(
                {
                    "entity_id": entity_id,
                    "entity_type": entity["entity_type"],
                    "canonical_name": entity["canonical_name"],
                    "workspace_id": None,
                    "normalized_name": entity["normalized_name"],
                    "aliases": aliases,
                    "_rank": rank,
                }
            )
        rows.sort(key=lambda r: (-r["_rank"], r["canonical_name"]))
        for row in rows:
            del row["_rank"]
        return rows[: params["limit"]]

    # --- queries -------------------------------------------------------------

    def _fulltext(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        org = params["organization_id"]
        terms = [t.lstrip("+").rstrip("*") for t in params["search"].split()]

        def hit(text: str) -> bool:
            words = _WORD.findall(text.lower())
            return all(any(w.startswith(t) for w in words) for t in terms)

        ranked: dict[str, float] = {}
        for entity_id, entity in self.entities.items():
            names = (entity["canonical_name"], entity["normalized_name"])
            if entity["organization_id"] == org and any(hit(n) for n in names):
                ranked[entity_id] = 1.0
        for alias in self.aliases:
            owner = self.entities.get(alias["owner"])
            if (
                alias["organization_id"] == org
                and owner is not None
                and owner["organization_id"] == org
                and (hit(alias["alias_name"]) or hit(alias["normalized_name"]))
                and self._alias_readable(cypher, READABLE_ALIAS_HIT, alias, params)
            ):
                ranked[alias["owner"]] = max(ranked.get(alias["owner"], 0.0), 0.5)
        return self._entity_rows(cypher, ranked, params)

    def _contains(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        org = params["organization_id"]
        name = params["name_query"].lower()
        normalized = params["normalized_query"].lower()
        ranked: dict[str, float] = {}
        for entity_id, entity in self.entities.items():
            if entity["organization_id"] != org:
                continue
            matched = (
                name in entity["canonical_name"].lower()
                or normalized in entity["normalized_name"].lower()
            )
            matched = matched or any(
                a["owner"] == entity_id
                and a["organization_id"] == org
                and self._alias_readable(cypher, READABLE_ALIAS_MATCH, a, params)
                and (name in a["alias_name"].lower() or normalized in a["normalized_name"])
                for a in self.aliases
            )
            if matched:
                ranked[entity_id] = 0.0
        return self._entity_rows(cypher, ranked, params)

    def _related(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        org = params["organization_id"]
        match = _DEPTH.search(cypher)
        assert match is not None, cypher
        depth = int(match.group(1))
        seeds = set(params["entity_ids"])
        hops: dict[str, int] = {}
        queue = deque((s, 0) for s in seeds if self.entities[s]["organization_id"] == org)
        seen = {s for s, _ in queue}
        while queue:
            node, dist = queue.popleft()
            if dist == depth:
                continue
            for edge_org, a, b in self.edges:
                if edge_org != org or node not in (a, b):
                    continue
                other = b if node == a else a
                if other in seen or self.entities[other]["organization_id"] != org:
                    continue
                seen.add(other)
                hops[other] = dist + 1
                queue.append((other, dist + 1))
        rows = [
            {
                "entity_id": entity_id,
                "entity_type": self.entities[entity_id]["entity_type"],
                "canonical_name": self.entities[entity_id]["canonical_name"],
                "hops": count,
            }
            for entity_id, count in hops.items()
            if entity_id not in seeds and self._entity_readable(cypher, entity_id, params)
        ]
        rows.sort(key=lambda r: (r["hops"], r["canonical_name"]))
        return rows[: params["limit"]]

    def _evidence(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        allowed = params["document_ids"]
        filtered = EVIDENCE_DOCUMENTS in cypher and allowed is not None
        rows = [
            {
                "entity_id": ev["entity_id"],
                "chunk_id": ev["chunk_id"],
                "source_document_id": ev["source_document_id"],
                "confidence": ev["confidence"],
            }
            for ev in self.evidence
            if ev["organization_id"] == params["organization_id"]
            and ev["entity_id"] in params["entity_ids"]
            and (not filtered or ev["source_document_id"] in allowed)
        ]
        return rows[: params["limit"]]
