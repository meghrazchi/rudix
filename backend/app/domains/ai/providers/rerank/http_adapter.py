"""HTTP rerank adapters (1.2.0, R12-03).

Two wire shapes cover the hosted and self-hosted rerankers:

- ``cohere``: ``{"model", "query", "documents", "top_n"}`` answered by
  ``{"results": [{"index", "relevance_score"}]}`` (Cohere, Jina, Voyage, vLLM, LiteLLM,
  Infinity, and other OpenAI-compatible gateways).
- ``tei``: ``{"query", "texts", "raw_scores": false, "truncate": true}`` answered by
  ``[{"index", "score"}]`` (Hugging Face Text Embeddings Inference cross-encoders).

Errors become provider errors with fixed messages: the endpoint's body (which may quote the
request or the key) is never read into an exception, a log line, or a response.
"""

from __future__ import annotations

import math
from time import perf_counter
from typing import Any, Literal

import httpx

from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderInternalError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    retry_after_from_headers,
)
from app.domains.ai.providers.protocols import RerankRequest, RerankResponse

RerankWireStyle = Literal["cohere", "tei"]


class RerankRequestRejectedError(ProviderPolicyBlockedError):
    """The endpoint accepted the credentials but refused the request body (400 or 422),
    for example because it needs a ``model`` the request did not name."""


def _raise_for_status(response: httpx.Response) -> None:
    code = response.status_code
    if code < 400:
        return
    if code in (401, 403):
        raise ProviderAuthenticationError("rerank endpoint rejected the credentials")
    if code == 429:
        raise ProviderQuotaExceededError(
            "rerank endpoint rate limit exceeded",
            retry_after_seconds=retry_after_from_headers(response.headers),
        )
    if code >= 500:
        raise ProviderInternalError("rerank endpoint returned a server error")
    if code in (400, 422):
        raise RerankRequestRejectedError("rerank endpoint refused the request body")
    raise ProviderPolicyBlockedError("rerank endpoint refused the request")


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise InvalidProviderResponseError("rerank endpoint returned a non-numeric score")
    score = float(value)
    if not math.isfinite(score):
        raise InvalidProviderResponseError("rerank endpoint returned a non-finite score")
    return min(1.0, max(0.0, score))


def _entries(payload: Any) -> list[Any]:
    entries = payload.get("results", payload.get("data")) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        raise InvalidProviderResponseError("rerank endpoint returned no result list")
    return entries


def parse_scores(payload: Any, *, count: int) -> list[float]:
    """Scores in input order from an endpoint payload; unreturned documents score 0."""
    scores: list[float | None] = [None] * count
    for entry in _entries(payload):
        if not isinstance(entry, dict):
            raise InvalidProviderResponseError("rerank endpoint returned a malformed result")
        index = entry.get("index")
        if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
            raise InvalidProviderResponseError("rerank endpoint returned an unknown index")
        if scores[index] is not None:
            raise InvalidProviderResponseError("rerank endpoint returned a duplicate index")
        raw = entry.get("relevance_score", entry.get("score"))
        scores[index] = _number(raw)
    return [score if score is not None else 0.0 for score in scores]


def reported_tokens(payload: Any) -> int:
    """Input tokens the endpoint reported in ``usage`` (0 when it reported none)."""
    usage = payload.get("usage") if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return 0
    for name in ("prompt_tokens", "total_tokens", "input_tokens"):
        value = usage.get(name)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return 0


class HttpRerankProvider:
    """``RerankProvider`` over HTTP for one endpoint, model, and key."""

    def __init__(
        self,
        *,
        url: str,
        model_name: str,
        api_key: str | None,
        timeout_seconds: float,
        style: RerankWireStyle,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url
        self._model_name = model_name
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._style: RerankWireStyle = style
        self._transport = transport

    @property
    def model_name(self) -> str:
        return self._model_name

    def _body(self, request: RerankRequest, model: str) -> dict[str, Any]:
        if self._style == "tei":
            return {
                "query": request.query,
                "texts": request.documents,
                "raw_scores": False,
                "truncate": True,
            }
        body: dict[str, Any] = {
            "query": request.query,
            "documents": request.documents,
            "top_n": request.top_n or len(request.documents),
        }
        if model:
            body["model"] = model
        return body

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        model = request.model or self._model_name
        if not request.documents:
            return RerankResponse(scores=[], model=model, latency_ms=0)
        started = perf_counter()
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.post(
                    self._url, json=self._body(request, model), headers=self._headers()
                )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("rerank endpoint timed out") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError("rerank endpoint unreachable") from exc
        _raise_for_status(response)
        try:
            payload = response.json()
        except ValueError as exc:
            raise InvalidProviderResponseError("rerank endpoint returned invalid JSON") from exc
        scores = parse_scores(payload, count=len(request.documents))
        return RerankResponse(
            scores=scores,
            model=model,
            latency_ms=int((perf_counter() - started) * 1000),
            prompt_tokens=reported_tokens(payload),
        )
