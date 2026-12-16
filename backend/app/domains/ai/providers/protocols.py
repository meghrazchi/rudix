from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.core.generation_determinism import active_determinism, current_seed

# R11-04: the provider-neutral request parts (messages, tools, cache hints, response schema)
# live in ``request_parts``; they are re-exported here so callers import one module.
from app.domains.ai.providers.request_parts import (
    TOOL_CHOICE_MODES,
    CacheHint,
    ChatMessage,
    ContentPart,
    InvalidChatRequestError,
    ProviderToolCall,
    ProviderToolSpec,
    ResponseSchema,
    StopReason,
    validate_request_parts,
)

# R12-04: OpenAI accepts prompt cache keys of up to 64 characters.
MAX_PROMPT_CACHE_KEY_CHARS = 64

__all__ = [
    "MAX_PROMPT_CACHE_KEY_CHARS",
    "TOOL_CHOICE_MODES",
    "CacheHint",
    "ChatCompletionChunk",
    "ChatCompletionProvider",
    "ChatCompletionRequest",
    "ChatCompletionResponse",
    "ChatMessage",
    "ContentPart",
    "EmbeddingProvider",
    "EmbeddingRequest",
    "EmbeddingResponse",
    "InvalidChatRequestError",
    "ProviderToolCall",
    "ProviderToolSpec",
    "RerankProvider",
    "RerankRequest",
    "RerankResponse",
    "ResponseSchema",
    "StopReason",
    "StreamingChatCompletionProvider",
]


@dataclass
class ChatCompletionRequest:
    """One chat completion call.

    The legacy shape is ``system_message`` plus one ``prompt``. R11-04 adds optional fields,
    all defaulting to that behaviour:

    - ``messages``: a whole conversation; when set it replaces ``prompt`` (which must then be
      ``""``) and ``system_message`` is sent first unless it is empty or the first message is a
      system one.
    - ``tools`` / ``tool_choice``: native tool calling (``auto``, ``none``, ``required``, or a
      declared tool name; ``None`` keeps the provider default). ``json_mode`` still defaults to
      True, so tool-calling requests should pass ``json_mode=False`` (OpenAI JSON object mode
      also requires the word "json" in the messages).
    - ``cache_hints``: prompt-cache breakpoints; providers with automatic caching ignore them.
    - ``response_schema``: structured JSON output; implies JSON output.
    - ``prompt_cache_key`` (R12-04): routing key for OpenAI prompt caching (a hash, never an
      identifier or prompt text); other providers ignore it.

    Adapters ignore what their provider does not support (see ``ProviderCapabilities``), so
    callers never branch on the provider. Inconsistent combinations raise
    ``InvalidChatRequestError`` at construction; adapters validate again before sending, so
    a request changed after construction is checked too (but should not be changed).
    """

    prompt: str
    model: str = ""
    temperature: float = 0.0
    json_mode: bool = True
    max_tokens: int | None = None
    system_message: str = "Answer questions only from retrieved document context."
    messages: list[ChatMessage] = field(default_factory=list)
    tools: list[ProviderToolSpec] = field(default_factory=list)
    tool_choice: str | None = None
    cache_hints: list[CacheHint] = field(default_factory=list)
    response_schema: ResponseSchema | None = None
    prompt_cache_key: str | None = None
    # R18-03: an evaluation item asks for a reproducible answer. ``seed`` is taken from the
    # enclosing ``deterministic_generation`` block (None otherwise) and sent only to providers
    # that support one; the block also pins ``temperature``.
    seed: int | None = field(default_factory=current_seed)

    def __post_init__(self) -> None:
        determinism = active_determinism()
        if determinism is not None:
            self.temperature = determinism.temperature
        self.validate()

    def validate(self) -> None:
        """Raise ``InvalidChatRequestError`` when the optional parts are inconsistent."""
        if self.messages and self.prompt:
            raise InvalidChatRequestError("prompt must be empty when messages are set")
        if self.prompt_cache_key is not None and not (
            0 < len(self.prompt_cache_key) <= MAX_PROMPT_CACHE_KEY_CHARS
        ):
            raise InvalidChatRequestError("prompt_cache_key must be 1-64 characters")
        validate_request_parts(
            messages=self.messages,
            tools=self.tools,
            tool_choice=self.tool_choice,
            cache_hints=self.cache_hints,
        )

    @property
    def uses_extended_fields(self) -> bool:
        """True when any R11-04 field is set (the legacy two-message shape does not apply)."""
        return bool(
            self.messages
            or self.tools
            or self.cache_hints
            or self.response_schema is not None
            or self.prompt_cache_key is not None
        )

    @property
    def wants_json(self) -> bool:
        """JSON output was asked for, through ``json_mode`` or a ``response_schema``."""
        return self.json_mode or self.response_schema is not None

    def effective_messages(self) -> list[ChatMessage]:
        """The conversation as sent: the legacy shape is always system then user."""
        if not self.messages:
            return [
                ChatMessage(role="system", content=self.system_message),
                ChatMessage(role="user", content=self.prompt),
            ]
        if self.system_message and self.messages[0].role != "system":
            return [ChatMessage(role="system", content=self.system_message), *self.messages]
        return list(self.messages)


@dataclass(frozen=True)
class ChatCompletionResponse:
    content: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: int
    # True when a stream reported no usage and the counts are chars / 4 estimates (R05-03).
    usage_estimated: bool = False
    # Prompt tokens served from the provider's prompt cache (OpenAI
    # usage.prompt_tokens_details.cached_tokens); 0 when not reported (R05-06).
    cached_prompt_tokens: int = 0
    # R11-04: tool calls the model asked for (empty when it answered in text), the
    # provider-neutral stop reason (``StopReason`` value, ``None`` when not reported), and the
    # prompt tokens written to the provider cache (Anthropic; 0 elsewhere).
    tool_calls: tuple[ProviderToolCall, ...] = ()
    stop_reason: str | None = None
    cache_write_tokens: int = 0

    @property
    def cached_input_tokens(self) -> int:
        """Provider-neutral name of ``cached_prompt_tokens`` (R11-04)."""
        return self.cached_prompt_tokens


@dataclass
class EmbeddingRequest:
    texts: list[str]
    model: str = ""


@dataclass(frozen=True)
class EmbeddingResponse:
    vectors: list[list[float]]
    model: str
    prompt_tokens: int
    total_tokens: int
    latency_ms: int


class ChatCompletionProvider(Protocol):
    """Provider-neutral interface for LLM chat completions."""

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        """Send a chat completion and return the structured response."""
        ...


@dataclass(frozen=True)
class ChatCompletionChunk:
    """One increment of a streamed chat completion (R05-03).

    ``text_delta`` is the raw content increment (may be empty). Usage fields are set only on
    the chunk that carries provider-reported usage (OpenAI: the last one with
    ``stream_options.include_usage``); ``None`` means not reported.
    """

    text_delta: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cached_prompt_tokens: int | None = None
    model: str | None = None
    finish_reason: str | None = None
    # Prompt tokens written to the provider cache (Anthropic, R11-05); ``None`` elsewhere.
    cache_write_tokens: int | None = None


@runtime_checkable
class StreamingChatCompletionProvider(Protocol):
    """Optional streaming interface; providers without it fall back to ``complete()``."""

    def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        """Yield the completion as it is generated. Closing the iterator (``aclose``)
        closes the underlying provider stream."""
        ...


class EmbeddingProvider(Protocol):
    """Provider-neutral interface for text embedding generation."""

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        """Generate embeddings for the given texts, in input order."""
        ...


@dataclass
class RerankRequest:
    """One rerank call (R12-03): score ``documents`` for relevance to ``query``.

    ``top_n`` asks the provider for the best ``top_n`` only (``None``: every document);
    ``model`` empty uses the adapter's configured model.
    """

    query: str
    documents: list[str]
    top_n: int | None = None
    model: str = ""


@dataclass(frozen=True)
class RerankResponse:
    """Relevance scores in input order (``scores[i]`` belongs to ``documents[i]``).

    Scores are in ``[0, 1]``, higher is more relevant; a document outside the provider's
    ``top_n`` scores 0. ``prompt_tokens`` is what the provider reported (0 when it does not).
    """

    scores: list[float]
    model: str
    latency_ms: int
    prompt_tokens: int = 0


class RerankProvider(Protocol):
    """Provider-neutral interface for a dedicated reranker (hosted API or cross-encoder)."""

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        """Score the request's documents; raise a ``ProviderError`` on failure."""
        ...
