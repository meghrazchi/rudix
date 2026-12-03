"""Dedicated reranker settings (1.2.0, R12-03).

The reranker adapter is chosen per organization by its ``rerank`` model profile, else by
``RERANK_DEFAULT_ADAPTER``:

- ``llm_listwise``: today's behaviour, the chat-model listwise reranker (the ``utility``
  profile, R12-02). ``RERANK_DEFAULT_PROVIDER`` and ``RERANK_DEFAULT_MODEL_NAME`` keep naming
  that reranker's LLM provider and model.
- ``api``: a hosted rerank endpoint (Cohere-style ``/rerank`` body), ``RERANK_API_URL``,
  ``RERANK_API_MODEL``, and ``RERANK_API_KEY``. An organization may use its own key (provider
  ``rerank`` on the model keys page).
- ``local``: a self-hosted cross-encoder (``RERANK_LOCAL_URL``), either a TEI ``/rerank``
  endpoint or an OpenAI-compatible (Cohere-style) one.

``llm_listwise`` stays the default until the R12-11 gate shows a replacement is at least as
accurate.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, field_validator

if TYPE_CHECKING:
    from app.core.config import Settings

RerankAdapterName = Literal["llm_listwise", "api", "local"]
RERANK_ADAPTERS: tuple[str, ...] = ("llm_listwise", "api", "local")
RerankLocalApiStyle = Literal["tei", "cohere"]


class RerankAdapterSettings(BaseModel):
    rerank_default_adapter: RerankAdapterName = "llm_listwise"
    # Hosted rerank endpoint (the full URL of its rerank route).
    rerank_api_url: AnyHttpUrl | None = None
    rerank_api_model: str = Field(default="", max_length=255)
    # WARNING: rerank_api_key is sensitive; never log it or return it in API responses.
    rerank_api_key: SecretStr | None = None
    rerank_api_timeout_seconds: float = Field(default=10.0, ge=0.1, le=120.0)
    # Self-hosted cross-encoder endpoint (the full URL of its rerank route).
    rerank_local_url: AnyHttpUrl | None = None
    rerank_local_model: str = Field(default="", max_length=255)
    rerank_local_api_style: RerankLocalApiStyle = "tei"
    rerank_local_api_key: SecretStr | None = None
    rerank_local_timeout_seconds: float = Field(default=10.0, ge=0.1, le=120.0)
    # Score cache of the dedicated adapters (organization-scoped, keyed by the chunk hash).
    rerank_score_cache_enabled: bool = True
    rerank_score_cache_ttl_seconds: int = Field(default=3600, ge=1, le=604_800)
    # llm_listwise early exit: skip the LLM calls when the top two vector scores are at least
    # this far apart (0 = off, today's behaviour).
    rerank_llm_early_exit_score_gap: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("rerank_api_model", "rerank_local_model")
    @classmethod
    def _validate_model_name(cls, value: str) -> str:
        cleaned = value.strip()
        if " " in cleaned:
            raise ValueError("rerank model names must not contain whitespace")
        return cleaned


def validate_rerank_adapters(settings: Settings) -> None:
    """A default adapter must have its endpoint configured."""
    if settings.rerank_default_adapter == "api" and settings.rerank_api_url is None:
        raise ValueError("RERANK_API_URL is required when RERANK_DEFAULT_ADAPTER=api")
    if settings.rerank_default_adapter == "local" and settings.rerank_local_url is None:
        raise ValueError("RERANK_LOCAL_URL is required when RERANK_DEFAULT_ADAPTER=local")
