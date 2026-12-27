"""Relation builders that read Postgres only (R14-03, R14-05; no model call by default).

Each builder implements ``RelationBuilder`` (see ``graph_relation_service``): it owns the
relation types it names and returns every relation of those types that touches the
document, scoped to the document's organization.
"""

from __future__ import annotations

from app.core.config import settings
from app.domains.graph.services.graph_relation_service import GraphRelationService, RelationBuilder
from app.domains.graph.services.relation_builders.co_citations import CoCitationsBuilder
from app.domains.graph.services.relation_builders.collections import CollectionsBuilder
from app.domains.graph.services.relation_builders.duplicates import DuplicatesBuilder
from app.domains.graph.services.relation_builders.folders import FoldersBuilder
from app.domains.graph.services.relation_builders.identifiers import IdentifiersBuilder
from app.domains.graph.services.relation_builders.near_duplicates import NearDuplicatesBuilder
from app.domains.graph.services.relation_builders.parts import PartsBuilder
from app.domains.graph.services.relation_builders.references import ReferencesBuilder
from app.domains.graph.services.relation_builders.shares_entity import SharesEntityBuilder
from app.domains.graph.services.relation_builders.similar import SimilarBuilder
from app.domains.graph.services.relation_builders.stated import AmendmentsBuilder
from app.domains.graph.services.relation_builders.topics import TopicsBuilder
from app.domains.graph.services.relation_builders.versions import VersionsBuilder


def metadata_relation_builders() -> tuple[RelationBuilder, ...]:
    """The builders of this package, in a fixed order.

    ``references`` runs first: it stores the document's own names and what it mentions, and
    the version, amendment, part and identifier builders match on them. The builders of the
    second group need Neo4j (entities), or give edges to something that is not a document.
    """
    stored: tuple[RelationBuilder, ...] = (
        ReferencesBuilder(),
        VersionsBuilder(),
        AmendmentsBuilder(),
        DuplicatesBuilder(),
        NearDuplicatesBuilder(),
        PartsBuilder(),
        IdentifiersBuilder(),
    )
    if not settings.enterprise_graph_enabled:
        return stored
    return (
        *stored,
        CollectionsBuilder(),
        FoldersBuilder(),
        TopicsBuilder(),
        CoCitationsBuilder(),
        SimilarBuilder(),
        SharesEntityBuilder(),
    )


def metadata_relation_service() -> GraphRelationService:
    """A relation service wired with the metadata builders."""
    return GraphRelationService(metadata_relation_builders())


__all__ = [
    "AmendmentsBuilder",
    "CoCitationsBuilder",
    "CollectionsBuilder",
    "DuplicatesBuilder",
    "FoldersBuilder",
    "IdentifiersBuilder",
    "NearDuplicatesBuilder",
    "PartsBuilder",
    "ReferencesBuilder",
    "SharesEntityBuilder",
    "SimilarBuilder",
    "TopicsBuilder",
    "VersionsBuilder",
    "metadata_relation_builders",
    "metadata_relation_service",
]
