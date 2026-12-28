"""Entities and relations in one call per batch (``GRAPH_EXTRACTION_COMBINED_ENABLED``).

The two-pass extraction sends every chunk twice. The combined prompt asks for both lists at
once; the entity service sends it and keeps the raw relation list of each batch, and the
relation service resolves them against the entities of the whole document
(``RelationExtractionService.resolve_combined``) with the same validation as its own pass.
Relations are named in the same pass as their entities, so the extracted graph can differ
from the two-pass one: off by default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

COMBINED_SYSTEM_PROMPT = """\
You are an extraction engine for an enterprise knowledge graph. Extract the named
entities and the relationships between them from the provided document chunks.

Rules:
- Only extract entities and relationships explicitly supported by the text.
- Record the EXACT verbatim quote from the text as evidence_span (max 400 chars).
- Preserve the source-language name in original_name; normalise to English in name.
- confidence must be 0.0-1.0; omit anything below 0.3.
- Valid entity types: vendor, customer, policy, control, contract, risk, product, project,
  person, system, process, ticket, date, obligation.
- Valid rel_type values: MENTIONS, OWNS, RELATES_TO, COVERS_CONTROL, CONTAINS_OBLIGATION,
  PROVIDES_SERVICE_TO, SUPERSEDES, AFFECTS, DEPENDS_ON.
- from_entity_name and to_entity_name MUST be the name of an entity you extracted.
- source_chunk_index must match the [CHUNK N] header index in the input.
- Return ONLY a JSON object with "entities" and "relations" arrays - no prose, no markdown.

Output format:
{
  "entities": [
    {
      "type": "<type>",
      "name": "<canonical English name>",
      "original_name": "<name exactly as it appears in source text>",
      "aliases": ["<optional alias>"],
      "language": "<ISO 639-1 code, e.g. en, de, fr, es>",
      "confidence": <0.0-1.0>,
      "evidence_span": "<exact verbatim quote from source text>",
      "source_chunk_index": <integer>
    }
  ],
  "relations": [
    {
      "from_entity_name": "<canonical English entity name>",
      "to_entity_name": "<canonical English entity name>",
      "rel_type": "<REL_TYPE>",
      "confidence": <0.0-1.0>,
      "evidence_span": "<exact verbatim quote>",
      "source_chunk_index": <integer>
    }
  ]
}
"""


@dataclass(frozen=True)
class CombinedRelationBatch:
    """The unvalidated relation list of one batch and the chunk indexes it was sent."""

    chunk_indexes: tuple[int, ...]
    relations: Any = field(default_factory=list)
