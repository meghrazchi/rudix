"""R12-03: rerank adapters (HTTP wire shapes, errors), route building, settings, key probe."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings, settings
from app.core.settings.rerank import validate_rerank_adapters
from app.domains.ai.pricing import estimate_cost
from app.domains.ai.providers import factory as provider_factory_module
from app.domains.ai.providers.context import CredentialSource
from app.domains.ai.providers.credential_resolver import ResolvedCredential, ResolvedRoute
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderInternalError,
    ProviderNotConfiguredError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.protocols import RerankRequest
from app.domains.ai.providers.rerank import factory as rerank_factory
from app.domains.ai.providers.rerank import http_adapter
from app.domains.ai.providers.rerank.http_adapter import (
    HttpRerankProvider,
    parse_scores,
    reported_tokens,
)
from app.domains.model_provider.services import credential_verifier

SECRET = "rk-secret-value-123"


def _provider(
    handler: Any, *, style: str = "cohere", api_key: str | None = SECRET, model: str = "rr-1"
) -> HttpRerankProvider:
    return HttpRerankProvider(
        url="https://rerank.example.com/v1/rerank",
        model_name=model,
        api_key=api_key,
        timeout_seconds=2.0,
        style=style,  # type: ignore[arg-type]
        transport=httpx.MockTransport(handler),
    )


# ---------------------------------------------------------------------------
# HTTP adapter: wire shapes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cohere_style_sends_documents_model_top_n_and_bearer_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.9},
                    {"index": 0, "relevance_score": 0.2},
                ],
                "usage": {"total_tokens": 42},
            },
        )

    response = await _provider(handler).rerank(RerankRequest(query="q", documents=["a", "b"]))

    assert response.scores == [0.2, 0.9]
    assert response.model == "rr-1" and response.prompt_tokens == 42
    body = json.loads(seen[0].content)
    assert body == {"query": "q", "documents": ["a", "b"], "top_n": 2, "model": "rr-1"}
    assert seen[0].headers["Authorization"] == f"Bearer {SECRET}"


@pytest.mark.asyncio
async def test_cohere_style_without_model_or_key_and_with_top_n() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.5}]})

    provider = _provider(handler, api_key=None, model="")
    response = await provider.rerank(RerankRequest(query="q", documents=["a", "b"], top_n=1))

    # A document outside top_n scores 0.
    assert response.scores == [0.5, 0.0]
    assert json.loads(seen[0].content) == {"query": "q", "documents": ["a", "b"], "top_n": 1}
    assert "Authorization" not in seen[0].headers
    assert provider.model_name == ""


@pytest.mark.asyncio
async def test_request_model_overrides_the_configured_model() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"index": 0, "score": 0.7}]})

    response = await _provider(handler).rerank(
        RerankRequest(query="q", documents=["a"], model="other")
    )
    assert seen[0]["model"] == "other" and response.model == "other"
    assert response.scores == [0.7]


@pytest.mark.asyncio
async def test_tei_style_sends_texts_and_parses_a_bare_list() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=[{"index": 0, "score": 1.7}, {"index": 1, "score": -2}])

    response = await _provider(handler, style="tei").rerank(
        RerankRequest(query="q", documents=["a", "b"])
    )
    assert seen[0] == {"query": "q", "texts": ["a", "b"], "raw_scores": False, "truncate": True}
    # Scores are clamped to [0, 1].
    assert response.scores == [1.0, 0.0]
    assert response.prompt_tokens == 0


@pytest.mark.asyncio
async def test_empty_documents_make_no_call() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - never called
        raise AssertionError("no call expected")

    response = await _provider(handler).rerank(RerankRequest(query="q", documents=[]))
    assert response.scores == [] and response.latency_ms == 0


# ---------------------------------------------------------------------------
# HTTP adapter: safe errors
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ProviderAuthenticationError),
        (403, ProviderAuthenticationError),
        (429, ProviderQuotaExceededError),
        (500, ProviderInternalError),
        (503, ProviderInternalError),
        (400, ProviderPolicyBlockedError),
    ],
)
@pytest.mark.asyncio
async def test_http_errors_map_to_provider_errors_without_the_body(
    status: int, error: type[Exception]
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status, text=f"bad key {SECRET} for query", headers={"retry-after": "3"}
        )

    with pytest.raises(error) as caught:
        await _provider(handler).rerank(RerankRequest(query="q", documents=["a"]))
    assert SECRET not in str(caught.value) and "query" not in str(caught.value)
    if status == 429:
        assert caught.value.retry_after_seconds == 3.0  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_timeout_and_connection_errors_are_safe() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"refused {SECRET}", request=request)

    with pytest.raises(ProviderTimeoutError):
        await _provider(timeout).rerank(RerankRequest(query="q", documents=["a"]))
    with pytest.raises(ProviderUnavailableError) as caught:
        await _provider(refused).rerank(RerankRequest(query="q", documents=["a"]))
    assert SECRET not in str(caught.value)


@pytest.mark.asyncio
async def test_invalid_json_body_is_an_invalid_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    with pytest.raises(InvalidProviderResponseError):
        await _provider(handler).rerank(RerankRequest(query="q", documents=["a"]))


@pytest.mark.parametrize(
    "payload",
    [
        {"results": "nope"},
        {"other": []},
        ["not-a-dict"],
        [{"index": 5, "score": 0.1}],
        [{"index": -1, "score": 0.1}],
        [{"index": True, "score": 0.1}],
        [{"index": "0", "score": 0.1}],
        [{"index": 0, "score": 0.1}, {"index": 0, "score": 0.2}],
        [{"index": 0, "score": "high"}],
        [{"index": 0, "score": True}],
        [{"index": 0}],
        [{"index": 0, "score": float("nan")}],
    ],
)
def test_malformed_payloads_are_rejected(payload: Any) -> None:
    with pytest.raises(InvalidProviderResponseError):
        parse_scores(payload, count=1)


def test_reported_tokens_reads_the_usage_fields() -> None:
    assert reported_tokens([]) == 0
    assert reported_tokens({"usage": None}) == 0
    assert reported_tokens({"usage": {"prompt_tokens": 7, "total_tokens": 9}}) == 7
    assert reported_tokens({"usage": {"input_tokens": 3}}) == 3
    assert reported_tokens({"usage": {"total_tokens": True, "input_tokens": -1}}) == 0


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def test_default_adapter_is_llm_listwise() -> None:
    assert Settings.model_fields["rerank_default_adapter"].default == "llm_listwise"
    assert Settings.model_fields["rerank_llm_early_exit_score_gap"].default == 0.0
    assert Settings.model_fields["rerank_default_candidate_chars"].default == 2000


def test_model_names_reject_whitespace() -> None:
    with pytest.raises(ValidationError):
        Settings(rerank_api_model="bad model")  # type: ignore[call-arg]
    assert Settings(rerank_local_model=" bge ").rerank_local_model == "bge"  # type: ignore[call-arg]


def test_default_adapter_needs_its_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    probe = settings.model_copy()
    probe.rerank_default_adapter = "api"
    probe.rerank_api_url = None
    with pytest.raises(ValueError, match="RERANK_API_URL"):
        validate_rerank_adapters(probe)
    probe.rerank_default_adapter = "local"
    probe.rerank_local_url = None
    with pytest.raises(ValueError, match="RERANK_LOCAL_URL"):
        validate_rerank_adapters(probe)
    probe.rerank_default_adapter = "llm_listwise"
    validate_rerank_adapters(probe)


def test_rerank_cost_uses_the_rerank_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "model_price_catalog", "")
    monkeypatch.setattr(settings, "rerank_input_cost_per_million_tokens_usd", 2.0)
    monkeypatch.setattr(settings, "rerank_output_cost_per_million_tokens_usd", 0.0)
    cost = estimate_cost("rerank", "rr-1", input_tokens=500_000, kind="rerank")
    assert cost == Decimal("1")


# ---------------------------------------------------------------------------
# Route building
# ---------------------------------------------------------------------------


def _configure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_api_url", "https://rerank.example.com/v1/rerank")
    monkeypatch.setattr(settings, "rerank_api_model", "rr-api")
    monkeypatch.setattr(settings, "rerank_api_key", SecretStr(SECRET))
    monkeypatch.setattr(settings, "rerank_local_url", "http://tei:8080/rerank")
    monkeypatch.setattr(settings, "rerank_local_model", "bge-reranker")
    monkeypatch.setattr(settings, "rerank_local_api_key", None)
    monkeypatch.setattr(settings, "rerank_local_api_style", "tei")


def test_platform_routes_for_api_and_local(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(monkeypatch)
    api = rerank_factory.build_platform_provider("api")
    assert (api.adapter, api.provider_key, api.model_name) == ("api", "rerank", "rr-api")
    assert api.credential_source is CredentialSource.platform
    assert api.provider._api_key == SECRET  # type: ignore[attr-defined]
    assert SECRET not in repr(api)
    assert api.endpoint == str(settings.rerank_api_url)
    local = rerank_factory.build_platform_provider("local", "custom")
    assert local.endpoint == "http://tei:8080/rerank"
    assert (local.provider_key, local.model_name) == ("local", "custom")
    assert local.provider._style == "tei"  # type: ignore[attr-defined]
    assert local.provider._api_key is None  # type: ignore[attr-defined]


def test_unconfigured_or_unknown_adapters_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_api_url", None)
    monkeypatch.setattr(settings, "rerank_local_url", None)
    for adapter in ("api", "local"):
        with pytest.raises(ProviderNotConfiguredError):
            rerank_factory.build_platform_provider(adapter)
    with pytest.raises(UnsupportedCapabilityError):
        rerank_factory.build_platform_provider("llm_listwise")


class _FakeResolver:
    def __init__(self, source: CredentialSource, base_url: str | None = None) -> None:
        self.source = source
        self.base_url = base_url
        self.marked: list[ResolvedCredential] = []
        self.touched: list[ResolvedCredential] = []
        self.fail_mark = False
        self.credential_id = uuid4()

    async def resolve(self, ctx: Any, provider: str) -> ResolvedRoute:
        assert provider == "rerank" and ctx.task_type == "rerank"
        return ResolvedRoute(
            credential=ResolvedCredential(provider=provider, source=self.source), state=None
        )

    async def load_secret(self, ctx: Any, credential: ResolvedCredential) -> ResolvedCredential:
        return ResolvedCredential(
            provider=credential.provider,
            source=CredentialSource.organization,
            credential_id=self.credential_id,
            version=3,
            secret=SecretStr("org-key-456"),
            base_url=self.base_url,
        )

    async def touch_last_used(self, ctx: Any, credential: ResolvedCredential) -> None:
        assert ctx.task_type == "rerank"
        self.touched.append(credential)

    async def mark_invalid(self, ctx: Any, credential: ResolvedCredential) -> bool:
        if self.fail_mark:
            raise RuntimeError("db down")
        self.marked.append(credential)
        return True


@pytest.mark.asyncio
async def test_route_uses_platform_when_org_keys_are_off_or_local(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    org = uuid4()
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    route = await rerank_factory.build_rerank_route("api", organization_id=org)
    assert route.credential_source is CredentialSource.platform
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    route = await rerank_factory.build_rerank_route("local", organization_id=org)
    assert route.provider_key == "local"


@pytest.mark.asyncio
async def test_route_uses_the_organization_key_and_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    resolver = _FakeResolver(CredentialSource.organization, "https://own.example.com/rerank")
    monkeypatch.setattr(provider_factory_module.default_provider_factory, "_resolver", resolver)

    route = await rerank_factory.build_rerank_route("api", organization_id=uuid4())

    assert route.credential_source is CredentialSource.organization
    assert route.credential_id == resolver.credential_id and route.credential_version == 3
    assert route.provider._url == "https://own.example.com/rerank"  # type: ignore[attr-defined]
    assert route.endpoint == "https://own.example.com/rerank"
    assert route.provider._api_key == "org-key-456"  # type: ignore[attr-defined]

    # Without a base URL of its own, the key goes to the platform endpoint.
    resolver.base_url = None
    route = await rerank_factory.build_rerank_route("api", organization_id=uuid4(), model_name="m")
    assert route.provider._url == str(settings.rerank_api_url)  # type: ignore[attr-defined]
    assert route.endpoint == str(settings.rerank_api_url)
    assert route.model_name == "m"

    monkeypatch.setattr(settings, "rerank_api_url", None)
    with pytest.raises(ProviderNotConfiguredError):
        await rerank_factory.build_rerank_route("api", organization_id=uuid4())


@pytest.mark.asyncio
async def test_route_falls_back_to_platform_key_when_the_org_has_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    resolver = _FakeResolver(CredentialSource.platform)
    monkeypatch.setattr(provider_factory_module.default_provider_factory, "_resolver", resolver)
    route = await rerank_factory.build_rerank_route("api", organization_id=uuid4())
    assert route.credential_source is CredentialSource.platform
    assert route.provider._api_key == SECRET  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_auth_failure_marks_only_organization_keys_invalid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    resolver = _FakeResolver(CredentialSource.organization)
    monkeypatch.setattr(provider_factory_module.default_provider_factory, "_resolver", resolver)
    org = uuid4()

    await rerank_factory.report_auth_failure(org, rerank_factory.build_platform_provider("api"))
    assert resolver.marked == []

    org_route = rerank_factory.RerankRoute(
        provider=rerank_factory.build_platform_provider("api").provider,
        adapter="api",
        provider_key="rerank",
        model_name="rr",
        credential_source=CredentialSource.organization,
        credential_id=resolver.credential_id,
        credential_version=2,
    )
    await rerank_factory.report_auth_failure(org, org_route)
    assert [(c.credential_id, c.version) for c in resolver.marked] == [(resolver.credential_id, 2)]

    resolver.fail_mark = True
    await rerank_factory.report_auth_failure(org, org_route)  # never raises


@pytest.mark.asyncio
async def test_success_records_use_of_organization_keys_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _configure(monkeypatch)
    resolver = _FakeResolver(CredentialSource.organization)
    monkeypatch.setattr(provider_factory_module.default_provider_factory, "_resolver", resolver)
    org = uuid4()

    await rerank_factory.report_success(org, rerank_factory.build_platform_provider("api"))
    assert resolver.touched == []

    org_route = rerank_factory.RerankRoute(
        provider=rerank_factory.build_platform_provider("api").provider,
        adapter="api",
        provider_key="rerank",
        model_name="rr",
        credential_source=CredentialSource.organization,
        credential_id=resolver.credential_id,
        credential_version=4,
    )
    await rerank_factory.report_success(org, org_route)
    assert [(c.provider, c.source, c.credential_id, c.version) for c in resolver.touched] == [
        ("rerank", CredentialSource.organization, resolver.credential_id, 4)
    ]


# ---------------------------------------------------------------------------
# Organization key verification probe
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_probe_reranks_a_fixed_word_on_the_key_url(monkeypatch: pytest.MonkeyPatch) -> None:
    _configure(monkeypatch)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 1.0}]})

    class _Mocked(HttpRerankProvider):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(http_adapter, "HttpRerankProvider", _Mocked)
    result = await credential_verifier.verify_key(
        "rerank", "org-key-456", "https://own.example.com/rerank"
    )
    assert result.ok
    assert str(seen[0].url) == "https://own.example.com/rerank"
    assert json.loads(seen[0].content)["documents"] == ["ping"]

    result = await credential_verifier.verify_key("rerank", "org-key-456", None)
    assert result.ok and str(seen[1].url) == str(settings.rerank_api_url)


@pytest.mark.asyncio
async def test_probe_without_a_platform_model_accepts_a_body_refusal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A 400/422 after the key was accepted verifies the key only when the probe could not
    name a model; 401 fails either way, and other refusals still fail."""
    _configure(monkeypatch)
    status = {"code": 400}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status["code"], json={"message": "model is required"})

    class _Mocked(HttpRerankProvider):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(http_adapter, "HttpRerankProvider", _Mocked)

    async def verify() -> credential_verifier.VerificationResult:
        return await credential_verifier.verify_key("rerank", "org-key-456", None)

    # With RERANK_API_MODEL set, a refused body is a real failure.
    assert (await verify()).reason == "invalid_key"
    monkeypatch.setattr(settings, "rerank_api_model", "")
    for code in (400, 422):
        status["code"] = code
        assert (await verify()).ok
    status["code"] = 401
    assert (await verify()).reason == "invalid_key"
    status["code"] = 404
    assert (await verify()).reason == "invalid_key"


@pytest.mark.asyncio
async def test_probe_without_endpoint_or_with_odd_errors_is_provider_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rerank_api_url", None)
    result = await credential_verifier.verify_key("rerank", "org-key-456", None)
    assert result.ok is False and result.reason == "provider_error"
    error = RuntimeError("x")
    assert credential_verifier._translate_rerank(error) is error
