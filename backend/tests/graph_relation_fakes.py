"""In-memory Neo4j stand-in for the document relation repository tests (R14-02).

The fake recognises the exact Cypher ``document_relation_repository`` generates and
applies the same semantics in Python: MERGE on node keys and on ``relation_id``,
``SET r += properties`` (a null value removes the key), organization-scoped deletes and
reads. Write transactions are counted and can be made to fail by index.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from neo4j import Query  # type: ignore[import-untyped]

from app.domains.graph.repositories import document_graph_deletion as deletion
from app.domains.graph.repositories import document_relation_repository as repo
from app.domains.graph.schema import NODE_KEYS
from app.domains.graph.schemas.document_relations import RELATION_ENDPOINTS, DocumentRelationType


def _match(cypher: str) -> tuple[str, DocumentRelationType | None]:
    for t in DocumentRelationType:
        if cypher == repo.upsert_relations_cypher(t):
            return "upsert", t
        if cypher == repo.delete_relations_cypher(t):
            return "delete", t
        if cypher == repo.relations_by_id_cypher(t):
            return "by_id", t
    if cypher == repo.DOCUMENT_RELATIONS_CYPHER:
        return "document", None
    raise AssertionError(f"unexpected cypher: {cypher}")


@dataclass
class FakeGraph:
    nodes: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    rels: dict[str, dict[str, Any]] = field(default_factory=dict)
    write_transactions: int = 0
    reads: int = 0
    fail_writes: set[int] = field(default_factory=set)
    fail_reads: bool = False
    read_queries: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    def session(self, **_: Any) -> FakeSession:
        return FakeSession(self)

    # --- semantics -------------------------------------------------------

    def upsert(self, t: DocumentRelationType, org: str, now: str, row: dict[str, Any]) -> None:
        from_label, to_label = RELATION_ENDPOINTS[t]
        start = (from_label, org, row["from_id"])
        end = (to_label, org, row["to_id"])
        self.nodes.setdefault(
            start, {"organization_id": org, NODE_KEYS[from_label]: row["from_id"]}
        )
        end_props = {"organization_id": org, NODE_KEYS[to_label]: row["to_id"]}
        if to_label == "Chunk":
            end_props["source_document_id"] = row["from_id"]
        self.nodes.setdefault(end, end_props)
        rel = self.rels.get(row["relation_id"])
        if rel is None:
            rel = {"type": t.value, "start": start, "end": end, "props": {"created_at": now}}
            rel["props"]["relation_id"] = row["relation_id"]
            self.rels[row["relation_id"]] = rel
        props = rel["props"]
        props.update(
            organization_id=org,
            source=row["source"],
            confidence=row["confidence"],
            updated_at=now,
        )
        for key, value in row["properties"].items():
            if value is None:
                props.pop(key, None)
            else:
                props[key] = value

    def delete(self, t: DocumentRelationType, org: str, row: dict[str, Any]) -> None:
        rel = self.rels.get(row["relation_id"])
        if rel and rel["type"] == t.value and rel["props"].get("organization_id") == org:
            del self.rels[row["relation_id"]]

    def read(self, cypher: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        kind, t = _match(cypher)
        org = params["organization_id"]
        if kind == "document":
            anchor = ("Document", org, params["document_id"])
            if anchor not in self.nodes:
                return []
            found = [
                r
                for r in self.rels.values()
                if r["type"] in params["types"]
                and anchor in (r["start"], r["end"])
                and r["props"].get("organization_id") == org
            ]
            rows = []
            for r in found:
                other = r["end"] if r["start"] == anchor else r["start"]
                rows.append(
                    {
                        "relation_type": r["type"],
                        "properties": dict(r["props"]),
                        "other_document_id": other[2] if other[0] == "Document" else None,
                        "starts_here": r["start"] == anchor,
                    }
                )
            return rows
        else:
            assert t is not None
            found = [
                self.rels[rid]
                for rid in params["relation_ids"]
                if rid in self.rels
                and self.rels[rid]["type"] == t.value
                and self.rels[rid]["props"].get("organization_id") == org
            ]
        return [{"relation_type": r["type"], "properties": dict(r["props"])} for r in found]

    def add_edge(
        self, rel_type: str, start: tuple[str, str, str], end: tuple[str, str, str]
    ) -> None:
        """An edge outside the relation vocabulary (EVIDENCE_FOR, HAS_EXTRACTION_RUN)."""
        for node in (start, end):
            self.nodes.setdefault(node, {"organization_id": node[1]})
        key = f"{rel_type}:{element_id(start)}:{element_id(end)}"
        props = {"organization_id": start[1]}
        self.rels[key] = {"type": rel_type, "start": start, "end": end, "props": props}

    def _drop_node(self, node: tuple[str, str, str]) -> None:
        self.nodes.pop(node, None)
        for key in [k for k, r in self.rels.items() if node in (r["start"], r["end"])]:
            del self.rels[key]

    def delete_document(self, kind: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        org = params["organization_id"]
        anchor = ("Document", org, params.get("document_id", ""))
        if kind == "ancestors":
            frontier = {
                r["end"]
                for r in self.rels.values()
                if r["type"] == "IN_FOLDER" and r["start"] == anchor
            }
            seen: set[tuple[str, str, str]] = set()
            for _ in range(deletion.MAX_FOLDER_DEPTH):
                frontier = {
                    r["end"]
                    for r in self.rels.values()
                    if r["type"] == "CHILD_OF" and r["start"] in frontier
                } - seen
                seen |= frontier
            return [{"endpoints": sorted(element_id(n) for n in seen if n[1] == org)}]
        if kind == "relations":
            found = [
                (key, r)
                for key, r in self.rels.items()
                if anchor in (r["start"], r["end"]) and r["type"] in params["relation_types"]
            ]
            related: list[str] = []
            endpoints: list[str] = []
            for key, r in found:
                other = r["end"] if r["start"] == anchor else r["start"]
                del self.rels[key]
                if other[1] != org:
                    continue
                if other[0] == "Document":
                    related.append(other[2])
                elif other[0] in {"Collection", "Folder", "Topic"}:
                    endpoints.append(element_id(other))
            return [
                {
                    "total": len(found),
                    "related_ids": sorted(set(related)),
                    "endpoints": sorted(set(endpoints)),
                }
            ]
        if kind == "chunks":
            chunks = [
                n
                for n, props in self.nodes.items()
                if n[0] == "Chunk"
                and n[1] == org
                and props.get("source_document_id") == params["document_id"]
            ]
            for node in chunks:
                self._drop_node(node)
            return [{"total": len(chunks)}]
        if kind == "runs":
            runs = {
                r["end"]
                for r in self.rels.values()
                if r["type"] == "HAS_EXTRACTION_RUN" and r["start"] == anchor
            }
            for node in runs:
                self._drop_node(node)
            return [{"total": len(runs)}]
        if kind == "node":
            present = anchor in self.nodes
            self._drop_node(anchor)
            return [{"total": int(present)}]
        pruned = 0
        for endpoint in params["endpoints"]:
            node = next((n for n in self.nodes if element_id(n) == endpoint), None)
            if node is None or node[1] != org:
                continue
            if any(r["end"] == node for r in self.rels.values()):
                continue
            self._drop_node(node)
            pruned += 1
        return [{"total": pruned}]

    def relations(self, org: str | None = None) -> list[dict[str, Any]]:
        return [
            r for r in self.rels.values() if org is None or r["props"]["organization_id"] == org
        ]


class _Result:
    def __init__(self, records: list[dict[str, Any]]) -> None:
        self._records = records

    async def data(self) -> list[dict[str, Any]]:
        return self._records


_DELETION_CYPHERS = {
    deletion.FOLDER_ANCESTORS_CYPHER: "ancestors",
    deletion.DELETE_DOCUMENT_RELATIONS_CYPHER: "relations",
    deletion.DELETE_DOCUMENT_CHUNKS_CYPHER: "chunks",
    deletion.DELETE_EXTRACTION_RUNS_CYPHER: "runs",
    deletion.DELETE_DOCUMENT_NODE_CYPHER: "node",
    deletion.PRUNE_ENDPOINTS_CYPHER: "prune",
}


def element_id(node: tuple[str, str, str]) -> str:
    return "|".join(node)


class _Tx:
    def __init__(self, graph: FakeGraph) -> None:
        self.graph = graph
        self.runs: list[tuple[str, dict[str, Any]]] = []

    async def run(self, cypher: str, **params: Any) -> _Result:
        kind = _DELETION_CYPHERS.get(cypher)
        if kind is not None:
            # R14-04 deletion statements read their own results inside the transaction.
            return _Result(self.graph.delete_document(kind, params))
        self.runs.append((cypher, params))
        return _Result([])


class FakeSession:
    def __init__(self, graph: FakeGraph) -> None:
        self.graph = graph

    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *_: Any) -> bool:
        return False

    async def execute_write(self, fn: Any) -> Any:
        index = self.graph.write_transactions
        self.graph.write_transactions += 1
        if index in self.graph.fail_writes:
            raise RuntimeError("neo4j unavailable: secret-host:7687")
        tx = _Tx(self.graph)
        out = await fn(tx)
        for cypher, params in tx.runs:  # commit
            kind, t = _match(cypher)
            assert t is not None
            for row in params["rows"]:
                if kind == "upsert":
                    self.graph.upsert(t, params["organization_id"], params["now"], row)
                else:
                    self.graph.delete(t, params["organization_id"], row)
        return out

    async def run(self, query: Query, **params: Any) -> _Result:
        self.graph.reads += 1
        self.graph.read_queries.append((query.text, params))
        if self.graph.fail_reads:
            raise RuntimeError("read failed: secret-host:7687")
        return _Result(self.graph.read(query.text, params))
