"""Trust-metadata record of the related-document expansion (R14-09).

Lists the documents whose chunks joined the answer context because they are related (in
the document relationship graph) to the top reranked sources, with the relation and a
stable reason code the UI translates. Identifiers, file names and codes only, never chunk
text. Every listed document passed the same citation-level authorization as retrieval.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class RelatedSourceRecord(BaseModel):
    """One related document added to the context."""

    document_id: str
    filename: str
    # The top source this document is related to.
    related_to_document_id: str
    relation_type: str
    # Stable reason code (``references``, ``superseded_by``, ``version_of`` ...).
    reason: str
    chunk_ids: list[str] = Field(default_factory=list)
    # True when this document supersedes the source it is related to.
    successor: bool = False


class OutdatedSourceRecord(BaseModel):
    """A source found by the search that a newer version, readable for the person, replaces."""

    document_id: str
    filename: str
    current_document_id: str
    current_filename: str
    # False: the old text is still in the context, after the current version if there is one.
    removed: bool = False


class RelatedSourcesRecord(BaseModel):
    """Outcome of the related-document expansion; ``None`` on the answer when it did not run.

    ``unavailable`` is true when the graph could not be read (the answer used the reranked
    context as it was). ``superseded_document_ids`` are top sources moved after their
    successor. ``injection_dropped_count`` counts related chunks left out because their text
    matched a prompt-injection pattern. ``outdated`` names the newer version of a source, and
    ``copies_removed_count`` counts texts left out because a copy already gave them.
    """

    applied: bool = False
    unavailable: bool = False
    added_chunk_count: int = 0
    superseded_document_ids: list[str] = Field(default_factory=list)
    injection_dropped_count: int = 0
    copies_removed_count: int = 0
    outdated: list[OutdatedSourceRecord] = Field(default_factory=list)
    sources: list[RelatedSourceRecord] = Field(default_factory=list)
