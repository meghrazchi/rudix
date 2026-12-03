"""In-memory semantics of the R14-07 relation reads, on top of ``FakeGraph``.

``QueryFakeGraph`` recognises the Cypher ``document_relation_queries`` generates (by its
shape; relation types, hops and depth are read back from the pattern) and evaluates it in
Python over the fake's nodes and relationships: organization predicates on nodes and
relationships, the confidence floor, the readable-document predicate on every node reached,
the score formula, ordering and ``LIMIT``. Writes still go through ``FakeGraph``, so a
relation sync and a read can share one graph.
"""

from __future__ import annotations

import re
from collections import deque
from datetime import datetime
from typing import Any

from graph_relation_fakes import FakeGraph

_TYPES = re.compile(r"\[r?:([A-Z_|]+)(?:\*1\.\.(\d+))?\]")
Node = tuple[str, str, str]


def _pattern(cypher: str) -> tuple[set[str], int]:
    match = _TYPES.search(cypher)
    assert match is not None, cypher
    return set(match.group(1).split("|")), int(match.group(2) or 1)


class QueryFakeGraph(FakeGraph):
    def read(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        if cypher.startswith("MATCH (d:Document") and "AS outgoing" in cypher:
            return self._related(cypher, params)
        if "shortestPath" in cypher:
            return self._path(cypher, params)
        if cypher.startswith("MATCH (seed:Document"):
            return self._neighbourhood(cypher, params)
        if cypher.startswith("MATCH (a:Document {organization_id: $organization_id})-[r:"):
            return self._edges(cypher, params)
        return super().read(cypher, params)

    # --- helpers ---------------------------------------------------------

    def add_document(self, org: str, doc: str) -> Node:
        node = ("Document", org, doc)
        self.nodes.setdefault(node, {"organization_id": org, "document_id": doc})
        return node

    def add_relation(
        self,
        rel_type: str,
        org: str,
        a: str,
        b: str,
        *,
        confidence: float = 1.0,
        rel_org: str | None = None,
        b_org: str | None = None,
        updated_at: str = "2026-12-01T00:00:00+00:00",
        **props: Any,
    ) -> str:
        start = self.add_document(org, a)
        end = self.add_document(b_org or org, b)
        relation_id = f"{rel_type}:{a}:{b}"
        self.rels[relation_id] = {
            "type": rel_type,
            "start": start,
            "end": end,
            "props": {
                "relation_id": relation_id,
                "organization_id": rel_org or org,
                "source": "metadata",
                "confidence": confidence,
                "updated_at": updated_at,
                **props,
            },
        }
        return relation_id

    @staticmethod
    def _readable(node: Node, params: dict[str, Any]) -> bool:
        allowed = params.get("allowed_document_ids")
        return (
            node[0] == "Document"
            and node[1] == params["organization_id"]
            and (allowed is None or node[2] in allowed)
        )

    def _edge_ok(self, rel: dict[str, Any], types: set[str], params: dict[str, Any]) -> bool:
        return (
            rel["type"] in types
            and rel["props"].get("organization_id") == params["organization_id"]
            and float(rel["props"].get("confidence") or 0.0) >= params["min_confidence"]
        )

    def _steps(
        self, node: Node, types: set[str], params: dict[str, Any]
    ) -> list[tuple[dict[str, Any], Node]]:
        out = []
        for rel in self.rels.values():
            if not self._edge_ok(rel, types, params):
                continue
            if rel["start"] == node:
                out.append((rel, rel["end"]))
            elif rel["end"] == node:
                out.append((rel, rel["start"]))
        return out

    @staticmethod
    def _weight(rel: dict[str, Any], params: dict[str, Any]) -> float:
        weights = params["weights"]
        return float(weights.get(rel["type"], 0.0)) * float(rel["props"].get("confidence") or 0)

    # --- reads -----------------------------------------------------------

    def _related(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        types, _ = _pattern(cypher)
        anchor = ("Document", params["organization_id"], params["document_id"])
        if anchor not in self.nodes:
            return []
        now = datetime.fromisoformat(params["now"])
        rows = []
        for rel, other in self._steps(anchor, types, params):
            if other == anchor or other[0] != "Document" or other[1] != anchor[1]:
                continue
            allowed = params["allowed_document_ids"]
            if allowed is not None and other[2] not in allowed:
                continue
            updated = rel["props"].get("updated_at")
            age = max(0, (now - datetime.fromisoformat(updated)).days) if updated else 0
            score = self._weight(rel, params) / (1.0 + age / params["recency_days"])
            rows.append(
                {
                    "document_id": other[2],
                    "relation_type": rel["type"],
                    "outgoing": rel["start"] == anchor,
                    "properties": dict(rel["props"]),
                    "score": score,
                }
            )
        rows.sort(key=lambda r: (-r["score"], r["document_id"], r["relation_type"]))
        return rows[: params["limit"]]

    def _path(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        types, hops = _pattern(cypher)
        org = params["organization_id"]
        start = ("Document", org, params["from_document_id"])
        end = ("Document", org, params["to_document_id"])
        if start not in self.nodes or end not in self.nodes:
            return []
        if not (self._readable(start, params) and self._readable(end, params)):
            return []
        queue: deque[tuple[Node, list[Node], list[dict[str, Any]]]] = deque([(start, [start], [])])
        seen = {start}
        while queue:
            node, nodes, rels = queue.popleft()
            if node == end:
                return [
                    {
                        "document_ids": [n[2] for n in nodes],
                        "relations": [
                            {
                                "relation_type": r["type"],
                                "from_document_id": r["start"][2],
                                "to_document_id": r["end"][2],
                                "properties": dict(r["props"]),
                            }
                            for r in rels
                        ],
                    }
                ]
            if len(rels) >= hops:
                continue
            for rel, nxt in sorted(self._steps(node, types, params), key=lambda s: s[1]):
                if nxt in seen or not self._readable(nxt, params):
                    continue
                seen.add(nxt)
                queue.append((nxt, [*nodes, nxt], [*rels, rel]))
        return []

    def _neighbourhood(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        types, depth = _pattern(cypher)
        org = params["organization_id"]
        seeds = [("Document", org, doc) for doc in params["document_ids"]]
        best: dict[str, tuple[int, float]] = {}

        def walk(node: Node, used: list[str], length: int, score: float) -> None:
            for rel, nxt in self._steps(node, types, params):
                rid = rel["props"]["relation_id"]
                if rid in used or not self._readable(nxt, params):
                    continue
                step_score = score * self._weight(rel, params)
                if nxt[2] not in params["document_ids"]:
                    hops, top = best.get(nxt[2], (length + 1, step_score))
                    best[nxt[2]] = (min(hops, length + 1), max(top, step_score))
                if length + 1 < depth:
                    walk(nxt, [*used, rid], length + 1, step_score)

        for seed in seeds:
            if seed in self.nodes and self._readable(seed, params):
                walk(seed, [], 0, 1.0)
        rows = [{"document_id": d, "hops": h, "score": s} for d, (h, s) in best.items()]
        rows.sort(key=lambda r: (-r["score"], r["hops"], r["document_id"]))
        return rows[: params["limit"]]

    def _edges(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        types, _ = _pattern(cypher)
        org = params["organization_id"]
        ids = set(params["document_ids"])
        rows = [
            {
                "relation_type": rel["type"],
                "from_document_id": rel["start"][2],
                "to_document_id": rel["end"][2],
                "properties": dict(rel["props"]),
            }
            for rel in self.rels.values()
            if self._edge_ok(rel, types, params)
            and rel["start"][1] == org
            and rel["end"][1] == org
            and rel["start"][2] in ids
            and rel["end"][2] in ids
        ]
        rows.sort(key=lambda r: (r["relation_type"], r["from_document_id"], r["to_document_id"]))
        return rows[: params["limit"]]
