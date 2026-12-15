"""Graph merge of an import (R17-07).

Nodes and relationships are merged under the NEW organization with the existing node keys
``(organization_id, <label>_id)``, so a retry changes nothing. Ids inside properties follow the
id mode. Without a driver (graph disabled) the stage is skipped and the result says so. Labels
and relationship types are checked against a strict identifier pattern before they enter a
query; everything else travels as parameters.
"""

from __future__ import annotations

import re
from typing import Any, Final

from app.core.config import settings
from app.domains.portability.archive import ArchiveMember
from app.domains.portability.services.apply.env import Run

NODES_PART = "graph_nodes"
EDGES_PART = "graph_relationships"
GRAPH_BATCH = 200
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_SNAKE = re.compile(r"(?<!^)(?=[A-Z])")
NODE_KEYS: Final[dict[str, str]] = {
    "Document": "document_id",
    "Chunk": "chunk_id",
    "Entity": "entity_id",
    "EntityAlias": "alias_id",
    "EntityResolutionDecision": "decision_id",
}


def key_property(labels: list[str], props: dict[str, Any]) -> str | None:
    for label in labels:
        key = NODE_KEYS.get(label) or f"{_SNAKE.sub('_', label).lower()}_id"
        if key in props:
            return key
    return None


def map_value(run: Run, value: Any) -> Any:
    if isinstance(value, str):
        return run.ids.any_id(value)
    if isinstance(value, list):
        return [map_value(run, v) for v in value]
    if isinstance(value, dict):
        return {k: map_value(run, v) for k, v in value.items()}
    return value


def _valid(names: list[str]) -> bool:
    return bool(names) and all(_IDENT.match(n) for n in names)


async def _run(run: Run, query: str, params: dict[str, Any]) -> None:
    driver: Any = run.env.graph_driver
    async with driver.session(database=settings.neo4j_database) as session:
        result = await session.run(query, params)
        await result.consume()


async def load_nodes(run: Run, member: ArchiveMember) -> None:
    part = run.state.part(NODES_PART)
    seen = 0
    async for batch in run.walk.batches(member, GRAPH_BATCH):
        seen += len(batch)
        fresh = seen > part.raw
        groups: dict[tuple[tuple[str, ...], str], list[dict[str, Any]]] = {}
        for row in batch:
            labels = [str(x) for x in row.get("labels") or []]
            props = map_value(run, dict(row.get("properties") or {}))
            key = key_property(labels, props)
            if key is None or not _valid(labels):
                if fresh:
                    run.state.add("graph_nodes_skipped")
                continue
            props["organization_id"] = str(run.new_org)
            run.graph_keys[str(row["id"])] = (labels[0], key, props[key])
            groups.setdefault((tuple(labels), key), []).append({"key": props[key], "props": props})
        if not fresh:
            continue  # pragma: no cover - defensive/resume path
        for (label_set, key), rows in groups.items():
            pattern = ":".join(f"`{x}`" for x in label_set)
            query = (
                f"UNWIND $rows AS row MERGE (n:{pattern} "
                f"{{organization_id: $org, `{key}`: row.key}}) SET n += row.props"
            )
            await _run(run, query, {"rows": rows, "org": str(run.new_org)})
            run.state.add("graph_nodes", len(rows))
        part.raw = seen
        await run.control.batch_done(run.state)
    part.done = True


async def load_relationships(run: Run, member: ArchiveMember) -> None:
    part = run.state.part(EDGES_PART)
    seen = 0
    async for batch in run.walk.batches(member, GRAPH_BATCH):
        seen += len(batch)
        if seen <= part.raw:
            continue  # pragma: no cover - defensive/resume path
        groups: dict[tuple[str, tuple[str, str], tuple[str, str], bool], list[dict[str, Any]]] = {}
        for row in batch:
            start = run.graph_keys.get(str(row.get("start")))
            end = run.graph_keys.get(str(row.get("end")))
            kind = str(row.get("type"))
            if start is None or end is None or not _valid([kind]):
                run.state.add("graph_relationships_skipped")
                continue
            props = map_value(run, dict(row.get("properties") or {}))
            item = {"a": start[2], "b": end[2], "props": props, "rid": props.get("relation_id")}
            groups.setdefault((kind, start[:2], end[:2], item["rid"] is not None), []).append(item)
        for (kind, (la, ka), (lb, kb), has_rid), rows in groups.items():
            pattern = " {relation_id: row.rid}" if has_rid else ""
            query = (
                "UNWIND $rows AS row "
                f"MATCH (a:`{la}` {{organization_id: $org, `{ka}`: row.a}}) "
                f"MATCH (b:`{lb}` {{organization_id: $org, `{kb}`: row.b}}) "
                f"MERGE (a)-[r:`{kind}`{pattern}]->(b) SET r += row.props"
            )
            await _run(run, query, {"rows": rows, "org": str(run.new_org)})
            run.state.add("graph_relationships", len(rows))
        part.raw = seen
        await run.control.batch_done(run.state)
    part.done = True
