"""Google Gemini (Gemini Developer API) chat and embedding provider settings (R11-06).

Active when ``LLM_DEFAULT_PROVIDER=gemini`` or ``EMBEDDING_DEFAULT_PROVIDER=gemini`` (platform
key) or, from R11-07, for an organization's own Gemini key. Model catalogues come from these
settings, not code constants, so a new Gemini model needs a setting change only.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, field_validator

from app.core.settings.ai_providers import parse_model_catalog

if TYPE_CHECKING:
    from app.core.config import Settings

# Largest embedding output the vector store accepts (QDRANT_VECTOR_SIZE upper bound).
MAX_EMBEDDING_DIMENSION = 8192


class GeminiSettings(BaseModel):
    # WARNING: gemini_api_key is sensitive; never log it or return it in API responses.
    gemini_api_key: SecretStr | None = None
    gemini_llm_model: str = Field(default="gemini-2.5-flash", min_length=3, max_length=128)
    # Chat model catalogue registered in the capability registry: comma-separated
    # model_name:context_window entries.
    gemini_chat_models: str = Field(
        default=("gemini-2.5-pro:1048576,gemini-2.5-flash:1048576,gemini-2.5-flash-lite:1048576"),
        max_length=4000,
    )
    gemini_embedding_model: str = Field(
        default="gemini-embedding-001", min_length=3, max_length=128
    )
    # Embedding model catalogue: comma-separated model_name:dimension entries. The dimension
    # is sent as output_dimensionality, checked on every returned vector, and stored with the
    # index (R11-08). With EMBEDDING_DEFAULT_PROVIDER=gemini it must equal QDRANT_VECTOR_SIZE.
    gemini_embedding_models: str = Field(default="gemini-embedding-001:3072", max_length=4000)
    # Longest input (tokens) an embedding model takes; recorded in the capability registry.
    gemini_embedding_max_input_tokens: int = Field(default=2048, ge=1, le=1_000_000)
    # Texts per embed_content call (the API takes at most 100).
    gemini_embedding_batch_size: int = Field(default=100, ge=1, le=100)
    # Gemini Developer API endpoint. Always passed to the SDK, so its GOOGLE_GEMINI_BASE_URL
    # environment fallback can never redirect platform-key traffic to another host.
    gemini_base_url: AnyHttpUrl = AnyHttpUrl("https://generativelanguage.googleapis.com/")
    gemini_timeout_seconds: float = Field(default=60.0, ge=1.0, le=600.0)
    # Gemini 3 models are tuned for the default temperature and can loop below it, so the
    # request temperature is sent only when this is enabled.
    gemini_send_sampling_params: bool = False

    @field_validator("gemini_llm_model", "gemini_embedding_model")
    @classmethod
    def validate_gemini_model_names(cls, value: str) -> str:
        cleaned = value.strip()
        if " " in cleaned:
            raise ValueError("model names must not contain whitespace")
        return cleaned


def gemini_embedding_dimensions(raw: str) -> dict[str, int]:
    """The embedding catalogue setting as ``{model_name: dimension}``."""
    return dict(parse_model_catalog(raw, value_name="dimension", max_value=MAX_EMBEDDING_DIMENSION))


def validate_gemini(settings: Settings) -> None:
    """Reject malformed Gemini catalogues, a Gemini default provider without a key, and a
    Gemini default embedding model whose dimension is not the vector store's (R11-06)."""
    try:
        parse_model_catalog(settings.gemini_chat_models)
    except ValueError as exc:
        raise ValueError(f"GEMINI_CHAT_MODELS is invalid: {exc}") from exc
    try:
        dimensions = gemini_embedding_dimensions(settings.gemini_embedding_models)
    except ValueError as exc:
        raise ValueError(f"GEMINI_EMBEDDING_MODELS is invalid: {exc}") from exc
    needs_chat_key = (
        settings.feature_enable_llm or settings.feature_enable_evaluations
    ) and settings.llm_default_provider == "gemini"
    embeddings = (
        settings.feature_enable_embeddings and settings.embedding_default_provider == "gemini"
    )
    if (needs_chat_key or embeddings) and settings.gemini_api_key is None:
        raise ValueError(
            "gemini_api_key is required when llm_default_provider=gemini or "
            "embedding_default_provider=gemini and the corresponding feature is enabled"
        )
    if not embeddings:
        return
    dimension = dimensions.get(settings.gemini_embedding_model)
    if dimension is None:
        raise ValueError("gemini_embedding_model must be listed in GEMINI_EMBEDDING_MODELS")
    if dimension != settings.qdrant_vector_size:
        raise ValueError(
            "the gemini_embedding_model dimension must equal qdrant_vector_size "
            "when embedding_default_provider=gemini"
        )
