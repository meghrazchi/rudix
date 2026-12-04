"""Relation builders that read Postgres only (R14-03, R14-05; no model call by default).

Each builder implements ``RelationBuilder`` (see ``graph_relation_service``): it owns the
relation types it names and returns every relation of those types that touches the
document, scoped to the document's organization.
"""

from __future__ import annotations

from app.domains.graph.services.graph_relation_service import GraphRelationService, RelationBuilder
from app.domains.graph.services.relation_builders.co_citations import CoCitationsBuilder
from app.domains.graph.services.relation_builders.collections import CollectionsBuilder
from app.domains.graph.services.relation_builders.duplicates import DuplicatesBuilder
from app.domains.graph.services.relation_builders.folders import FoldersBuilder
from app.domains.graph.services.relation_builders.near_duplicates import NearDuplicatesBuilder
from app.domains.graph.services.relation_builders.references import ReferencesBuilder
from app.domains.graph.services.relation_builders.shares_entity import SharesEntityBuilder
from app.domains.graph.services.relation_builders.similar import SimilarBuilder
from app.domains.graph.services.relation_builders.topics import TopicsBuilder
from app.domains.graph.services.relation_builders.versions import VersionsBuilder


def metadata_relation_builders() -> tuple[RelationBuilder, ...]:
    """The builders of this package, in a fixed order."""
    return (
        VersionsBuilder(),
        DuplicatesBuilder(),
        CollectionsBuilder(),
        FoldersBuilder(),
        TopicsBuilder(),
        NearDuplicatesBuilder(),
        CoCitationsBuilder(),
        ReferencesBuilder(),
        SimilarBuilder(),
        SharesEntityBuilder(),
    )


def metadata_relation_service() -> GraphRelationService:
    """A relation service wired with the metadata builders."""
    return GraphRelationService(metadata_relation_builders())


__all__ = [
    "CoCitationsBuilder",
    "CollectionsBuilder",
    "DuplicatesBuilder",
    "FoldersBuilder",
    "NearDuplicatesBuilder",
    "ReferencesBuilder",
    "SharesEntityBuilder",
    "SimilarBuilder",
    "TopicsBuilder",
    "VersionsBuilder",
    "metadata_relation_builders",
    "metadata_relation_service",
]
