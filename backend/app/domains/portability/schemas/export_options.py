"""Options of the full organization export request (R17-09). No imports from other domains."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ExportKind = Literal["metadata_v1", "full"]
DateScope = Literal["chat", "usage", "audit"]


def _all_scopes() -> list[DateScope]:
    return ["chat", "usage", "audit"]


class FullExportOptions(BaseModel):
    """Options of ``kind: "full"``; the defaults give the complete archive."""

    model_config = ConfigDict(extra="forbid")

    strict: bool = False
    freeze: bool = False
    include_objects: bool = True
    include_vectors: bool = True
    include_graph: bool = True
    exclude_evaluation_results: bool = False
    date_from: datetime | None = None
    date_to: datetime | None = None
    date_scopes: list[DateScope] = Field(default_factory=_all_scopes, max_length=3)
