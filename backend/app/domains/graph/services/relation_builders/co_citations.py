"""``CO_CITED_WITH`` relations from answers that cite two documents (R14-03).

Counts, per other document, the answers (chat messages) that cite both it and this
document. Pairs seen in at least ``GRAPH_CO_CITATION_MIN_COUNT`` answers become a
symmetric relation with property ``count``. The other document is read inside the
organization, so citations never link across organizations. No answer text is read.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, max_relations
from app.models.citation import Citation
from app.models.document import Document


class CoCitationsBuilder:
    name = "co_citations"
    relation_types = (DocumentRelationType.CO_CITED_WITH,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        mine, theirs = aliased(Citation), aliased(Citation)
        answers = func.count(distinct(mine.chat_message_id))
        rows = (
            await session.execute(
                select(theirs.document_id, answers)
                .join(mine, mine.chat_message_id == theirs.chat_message_id)
                .join(Document, Document.id == theirs.document_id)
                .where(
                    mine.document_id == document.id,
                    theirs.document_id != document.id,
                    Document.organization_id == document.organization_id,
                    Document.status.not_in(INACTIVE_STATUSES),
                )
                .group_by(theirs.document_id)
                .having(answers >= int(settings.graph_co_citation_min_count))
                .order_by(answers.desc(), theirs.document_id)
                .limit(max_relations())
            )
        ).all()
        org = str(document.organization_id)
        return [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.CO_CITED_WITH,
                from_id=str(document.id),
                to_id=str(other_id),
                source=RelationSource.USAGE,
                properties={"count": int(count)},
            )
            for other_id, count in rows
        ]
