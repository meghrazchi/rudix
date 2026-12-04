"""Owner API contracts for the organization's embedding provider and model (1.1.0, R11-08).

Responses name providers, models, vector sizes, generation numbers, and whether the
organization's own key or the platform key is used. They never carry a key, a key's last
digits, a collection name, or another organization's data.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

KeySource = Literal["organization", "platform"]


class OrgEmbeddingModelOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str
    vector_size: int


class OrgEmbeddingProviderOption(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    supports_embeddings: bool
    available: bool = Field(description="A key (organization or platform) can be used now.")
    key_source: KeySource | None = None
    reason: str | None = Field(default=None, description="Safe reason code when unavailable.")
    models: list[OrgEmbeddingModelOption] = Field(default_factory=list)


class OrgEmbeddingCurrent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    index: Literal["platform", "organization"]
    provider: str
    model: str
    vector_size: int
    generation: int | None = None
    activated_at: datetime | None = None
    key_source: KeySource | None = None
    available: bool


class OrgEmbeddingBuilding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation: int
    provider: str
    model: str
    vector_size: int
    documents_total: int
    documents_done: int
    started_at: datetime


class OrgEmbeddingStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current: OrgEmbeddingCurrent
    building: OrgEmbeddingBuilding | None = None
    providers: list[OrgEmbeddingProviderOption]
    notice: str | None = Field(
        default=None,
        description=(
            "add_embedding_key: no key can embed for the organization (Anthropic has no "
            "embeddings); platform_embedding_key: the organization's Anthropic key is used "
            "for chat while documents are embedded with the platform key."
        ),
    )
    message: str | None = None


class OrgEmbeddingChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=128)


class OrgEmbeddingChangeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["building", "unchanged"]
    generation: int | None = None
    provider: str
    model: str
    vector_size: int
