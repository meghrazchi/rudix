"""The chat planner over the generated documents, with the relations read from the database."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domains.chat.services.relation_context import (
    is_newer,
    plan_relation_context,
    wanted_documents,
)
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.documents.extraction.document_names import identifiers_in
from app.domains.graph.repositories.stored_relation_queries import StoredRelationQueries
from app.domains.graph.services.relation_builders.references import identifier_patterns
from app.models.document_relation import StoredDocumentRelation
from scripts.graph_relations.corpus import Question
from scripts.graph_relations.evaluate import Edge, Expand, Search
from scripts.graph_relations.world import World

_HOPS = 4


async def stored_edges(factory: async_sessionmaker[AsyncSession], world: World) -> list[Edge]:
    async with factory() as session:
        rows = (await session.execute(select(StoredDocumentRelation))).scalars().all()
    return [
        Edge(
            row.relation_type,
            world.keys[str(row.from_document_id)],
            world.keys[str(row.to_document_id)],
        )
        for row in rows
    ]


async def unreadable_shown(factory: async_sessionmaker[AsyncSession], world: World) -> int:
    """Documents a person may not read that the reads show; every second one is unreadable."""
    queries = StoredRelationQueries(factory)
    shown = 0
    for number, org in enumerate(world.orgs):
        documents = [str(i) for key, i in sorted(world.ids.items()) if int(key[0]) == number]
        readable = documents[::2]
        hidden = set(documents) - set(readable)
        for document in readable:
            related = await queries.related_documents(
                organization_id=org, document_id=document, allowed_document_ids=readable
            )
            shown += sum(row.document_id in hidden for row in related)
        around = await queries.neighbourhood(
            organization_id=org,
            document_ids=readable[:20],
            depth=2,
            limit=1000,
            allowed_document_ids=readable,
        )
        shown += sum(node.document_id in hidden for node in around.nodes)
    return shown


def relation_context(factory: async_sessionmaker[AsyncSession], world: World) -> Expand:
    """An ``Expand`` that reads and plans as the chat stage does."""
    queries = StoredRelationQueries(factory)
    names = {str(world.ids[chunk.doc.key]): chunk.doc.filename for chunk in world.chunks}
    searches = [
        Search([chunk for chunk in world.chunks if chunk.doc.org == number])
        for number in range(len(world.orgs))
    ]

    async def expand(
        question: Question, selected: list[RetrievedChunk], pool: list[RetrievedChunk]
    ) -> list[RetrievedChunk]:
        org = int(question.family[0])
        documents = list(dict.fromkeys(str(chunk.document_id) for chunk in selected))
        relations: dict[str, list[Any]] = {}
        frontier = documents
        for _hop in range(_HOPS):
            found = await queries.related_to_many(
                organization_id=world.orgs[org], document_ids=frontier
            )
            relations |= found
            frontier = [
                related.document_id
                for rows in found.values()
                for related in rows
                if (is_newer(related) or related.relation_type.value == "DUPLICATE_OF")
                and related.document_id not in relations
            ]
            if not frontier:
                break
        wanted = set(wanted_documents(documents, relations, 12))
        have = {chunk.chunk_id for chunk in selected}
        candidates: dict[str, list[RetrievedChunk]] = {}
        for chunk in [
            *(c for c in pool if str(c.document_id) in wanted),
            *searches[org].inside(question.text, wanted, 2),
        ]:
            rows = candidates.setdefault(str(chunk.document_id), [])
            if chunk.chunk_id not in {*have, *(row.chunk_id for row in rows)}:
                rows.append(chunk)
        return plan_relation_context(
            question.text,
            selected=selected,
            retrieved=pool,
            relations=relations,
            candidates=candidates,
            names=names,
            numbers=identifiers_in(question.text, identifier_patterns()),
        ).chunks

    return expand
