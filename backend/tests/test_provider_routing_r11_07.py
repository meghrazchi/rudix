"""Organization-aware provider routing (1.1.0, R11-07): factory, routed providers, breakers.

A fake resolver stands in for the database; fake adapters stand in for the SDK clients, so
the tests prove which key a call uses without any network.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from pydantic import SecretStr

from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.providers import routing
from app.domains.ai.providers.client_cache import OrgProviderClients, ProviderClientCache
from app.domains.ai.providers.context import CredentialSource, PreparedCall, ProviderContext
from app.domains.ai.providers.credential_resolver import (
    CredentialResolver,
    OrgProviderResolutionState,
    ResolvedCredential,
    ResolvedRoute,
)
from app.domains.ai.providers.errors import (
    ModelProfileNotAllowedError,
    ProviderAuthenticationError,
    ProviderContextMismatchError,
    ProviderNotConfiguredError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.domains.ai.providers.factory import ProviderFactory
from app.domains.ai.providers.protocols import (
    ChatCompletionChunk,
    ChatCompletionRequest,
    ChatCompletionResponse,
    EmbeddingRequest,
    EmbeddingResponse,
)
from app.domains.ai.providers.resilience import BreakerOpenError, BreakerRegistry, unwrap

ORG_A = UUID("00000000-0000-0000-0000-00000000000a")
ORG_B = UUID("00000000-0000-0000-0000-00000000000b")


class FakeChat:
    """An adapter that answers with the key it was built on."""

    def __init__(self, key: str, *, fail: BaseException | None = None) -> None:
        self.key = key
        self.fail = fail
        self.requests: list[ChatCompletionRequest] = []

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletionResponse:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        return ChatCompletionResponse(
            content=self.key,
            model=request.model or "default",
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
            latency_ms=1,
        )


class FakeStreamingChat(FakeChat):
    async def stream(self, request: ChatCompletionRequest) -> AsyncIterator[ChatCompletionChunk]:
        self.requests.append(request)
        if self.fail is not None:
            raise self.fail
        yield ChatCompletionChunk(text_delta=self.key, model=request.model or "default")


class FakeEmbedding:
    def __init__(self, key: str, *, fail: BaseException | None = None) -> None:
        self.key = key
        self.fail = fail

    async def embed(self, request: EmbeddingRequest) -> EmbeddingResponse:
        if self.fail is not None:
            raise self.fail
        return EmbeddingResponse(
            vectors=[[1.0]], model=self.key, prompt_tokens=1, total_tokens=1, latency_ms=1
        )


def _row_id(org: UUID, provider: str, secret: str) -> UUID:
    """A stable credential id per stored key: a new key (even at the same version) is a new row."""
    return uuid5(NAMESPACE_URL, f"{org}/{provider}/{secret}")


class FakeResolver(CredentialResolver):
    """Per-organization keys in memory: ``keys[org][provider] = (version, secret)``."""

    def __init__(self) -> None:
        super().__init__()
        self.keys: dict[UUID, dict[str, tuple[int, str]]] = {}
        self.states: dict[UUID, OrgProviderResolutionState] = {}
        self.flag_off: set[UUID] = set()
        self.loads: list[tuple[UUID, str]] = []
        self.touched: list[UUID] = []
        self.invalid: list[tuple[UUID, str, int | None]] = []
        self.invalid_ids: list[UUID | None] = []

    async def resolve(self, ctx: ProviderContext, provider: str) -> ResolvedRoute:
        org = ctx.organization_id
        if org in self.flag_off:
            return ResolvedRoute(ResolvedCredential(provider, CredentialSource.platform), None)
        state = self.states.get(org, OrgProviderResolutionState())
        entry = self.keys.get(org, {}).get(provider)
        if entry is None:
            if state.own_keys_only:
                raise ProviderNotConfiguredError()
            return ResolvedRoute(ResolvedCredential(provider, CredentialSource.platform), state)
        credential = ResolvedCredential(
            provider,
            CredentialSource.organization,
            credential_id=_row_id(org, provider, entry[1]),
            version=entry[0],
        )
        return ResolvedRoute(credential, state)

    async def load_secret(
        self, ctx: ProviderContext, credential: ResolvedCredential
    ) -> ResolvedCredential:
        self.loads.append((ctx.organization_id, credential.provider))
        version, secret = self.keys[ctx.organization_id][credential.provider]
        return ResolvedCredential(
            credential.provider,
            CredentialSource.organization,
            credential_id=_row_id(ctx.organization_id, credential.provider, secret),
            version=version,
            secret=SecretStr(secret),
        )

    async def touch_last_used(self, ctx: ProviderContext, credential: ResolvedCredential) -> None:
        self.touched.append(ctx.organization_id)

    async def mark_invalid(self, ctx: ProviderContext, credential: ResolvedCredential) -> bool:
        self.invalid.append((ctx.organization_id, credential.provider, credential.version))
        self.invalid_ids.append(credential.credential_id)
        return True


@pytest.fixture
def enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "llm_default_provider", "openai")
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> dict[str, OrgProviderClients]:
    """Org clients built per key: ``build_org_clients`` records the key it got."""
    clients: dict[str, OrgProviderClients] = {}

    def build(
        factory: ProviderFactory, provider: str, api_key: str, base_url: str | None = None
    ) -> OrgProviderClients:
        made = OrgProviderClients(
            chat=FakeStreamingChat(api_key),
            embedding=None if provider == "anthropic" else FakeEmbedding(api_key),
        )
        clients[api_key] = made
        return made

    monkeypatch.setattr("app.domains.ai.providers.factory.build_org_clients", build)
    return clients


def _factory(resolver: FakeResolver | None = None) -> tuple[ProviderFactory, FakeResolver]:
    factory = ProviderFactory()
    factory.resolver = resolver or FakeResolver()
    factory._chat_providers["openai"] = FakeStreamingChat("platform")
    factory._chat_providers["anthropic"] = FakeChat("platform-anthropic")
    factory._embedding_providers["openai"] = FakeEmbedding("platform")
    return factory, factory.resolver  # type: ignore[return-value]


def _req(model: str = "gpt-x") -> ChatCompletionRequest:
    return ChatCompletionRequest(prompt="q", model=model, json_mode=False)


# --- flag off: today's behaviour ------------------------------------------------------------


async def test_flag_off_returns_platform_providers_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    factory, resolver = _factory()
    provider = factory.get_chat_provider("openai")
    assert unwrap(provider) is factory._chat_providers["openai"]
    assert factory.get_embedding_provider("openai") is factory._embedding_providers["openai"]
    with tenant_context_scope(ORG_A):
        assert (await provider.complete(_req())).content == "platform"
        # A routed provider built earlier also stays on the platform key.
        routed = factory.get_chat_provider_for(ProviderContext(ORG_A), "openai")
        assert (await routed.complete(_req())).content == "platform"
    assert resolver.loads == []


async def test_default_resolver_is_the_module_singleton() -> None:
    from app.domains.ai.providers.credential_resolver import default_credential_resolver

    assert ProviderFactory().resolver is default_credential_resolver


# --- organization keys ----------------------------------------------------------------------


@pytest.mark.usefixtures("enabled")
async def test_org_key_is_used_and_clients_are_cached(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a1")}
    provider = factory.get_chat_provider("openai")
    assert factory.get_chat_provider("openai") is provider

    with tenant_context_scope(ORG_A):
        assert (await provider.complete(_req())).content == "key-a1"
        assert (await provider.complete(_req())).content == "key-a1"
    assert resolver.loads == [(ORG_A, "openai")]
    assert resolver.touched == [ORG_A, ORG_A]
    assert factory._chat_providers["openai"].requests == []  # type: ignore[attr-defined]

    # Rotation: a new version builds a new client and drops the old one.
    resolver.keys[ORG_A]["openai"] = (2, "key-a2")
    with tenant_context_scope(ORG_A):
        assert (await provider.complete(_req())).content == "key-a2"
    assert len(factory.client_cache) == 1


@pytest.mark.isolation
@pytest.mark.usefixtures("enabled")
async def test_org_a_calls_never_use_org_b_key(built: dict[str, OrgProviderClients]) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    resolver.keys[ORG_B] = {"openai": (1, "key-b")}
    chat = factory.get_chat_provider()
    embed = factory.get_embedding_provider()
    for org, key in ((ORG_A, "key-a"), (ORG_B, "key-b"), (ORG_A, "key-a")):
        with tenant_context_scope(org):
            assert (await chat.complete(_req())).content == key
            assert (await embed.embed(EmbeddingRequest(texts=["t"], model="m"))).model == key
    # A provider bound to org A refuses to run inside org B's tenant context.
    bound = factory.get_chat_provider_for(ProviderContext(ORG_A))
    with tenant_context_scope(ORG_B), pytest.raises(ProviderContextMismatchError):
        await bound.complete(_req())
    bound_embed = factory.get_embedding_provider_for(ProviderContext(ORG_A))
    with tenant_context_scope(ORG_B), pytest.raises(ProviderContextMismatchError):
        await bound_embed.embed(EmbeddingRequest(texts=["t"], model="m"))
    # Outside any tenant context the bound provider uses its own organization.
    assert (await bound.complete(_req())).content == "key-a"


@pytest.mark.usefixtures("enabled")
async def test_platform_fallback_and_flag_off_org(built: dict[str, OrgProviderClients]) -> None:
    factory, resolver = _factory()
    resolver.flag_off.add(ORG_B)
    provider = factory.get_chat_provider()
    embed = factory.get_embedding_provider()
    for org in (ORG_A, ORG_B):
        with tenant_context_scope(org):
            assert (await provider.complete(_req())).content == "platform"
            assert (await embed.embed(EmbeddingRequest(texts=["t"], model="m"))).model == (
                "platform"
            )
    assert built == {}


@pytest.mark.usefixtures("enabled")
async def test_own_keys_only_refuses_without_platform_call() -> None:
    factory, resolver = _factory()
    resolver.states[ORG_A] = OrgProviderResolutionState(own_keys_only=True)
    with tenant_context_scope(ORG_A), pytest.raises(ProviderNotConfiguredError) as caught:
        await factory.get_chat_provider().complete(_req())
    assert str(caught.value) == "provider_not_configured"
    assert factory._chat_providers["openai"].requests == []  # type: ignore[attr-defined]


@pytest.mark.usefixtures("enabled")
async def test_unscoped_calls_use_platform_and_warn_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, resolver = _factory()
    warnings: list[dict[str, Any]] = []
    monkeypatch.setattr(routing, "_unscoped_warned", set())
    monkeypatch.setattr(routing.logger, "warning", lambda event, **kwargs: warnings.append(kwargs))
    provider = factory.get_chat_provider()
    assert (await provider.complete(_req())).content == "platform"
    assert (await provider.complete(_req())).content == "platform"
    await factory.get_embedding_provider().embed(EmbeddingRequest(texts=["t"], model="m"))
    assert [w["kind"] for w in warnings] == ["chat", "embedding"]
    assert resolver.loads == []


# --- model policy ---------------------------------------------------------------------------


@pytest.mark.usefixtures("enabled")
async def test_disabled_model_uses_fallback_model_or_is_refused(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    resolver.states[ORG_A] = OrgProviderResolutionState(
        disabled_models=["gpt-old", " "], fallback_model="gpt-new"
    )
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        assert (await provider.complete(_req("gpt-old"))).model == "gpt-new"
        assert (await provider.complete(_req("gpt-ok"))).model == "gpt-ok"
    resolver.states[ORG_A] = OrgProviderResolutionState(
        disabled_models=["gpt-old", "gpt-new"], fallback_model="gpt-new"
    )
    with tenant_context_scope(ORG_A), pytest.raises(ModelProfileNotAllowedError):
        await provider.complete(_req("gpt-old"))
    # The policy applies on the platform key too.
    resolver.keys.pop(ORG_A)
    resolver.states[ORG_A] = OrgProviderResolutionState(disabled_models=["gpt-old"])
    with tenant_context_scope(ORG_A), pytest.raises(ModelProfileNotAllowedError):
        await provider.complete(_req("gpt-old"))


def test_model_policy_uses_the_default_model_when_the_request_has_none() -> None:
    state = OrgProviderResolutionState(disabled_models=["base"], fallback_model="alt")
    request = ChatCompletionRequest(prompt="q", json_mode=False)
    assert routing.apply_model_policy(state, request, "base").model == "alt"
    assert routing.apply_model_policy(state, request, "other") is request


# --- auth failure and breakers --------------------------------------------------------------


@pytest.mark.usefixtures("enabled")
async def test_auth_failure_marks_invalid_and_does_not_fall_back(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (4, "key-a")}
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        await provider.complete(_req())
        built["key-a"].chat.fail = ProviderAuthenticationError("rejected")
        with pytest.raises(ProviderAuthenticationError):
            await provider.complete(_req())
    assert resolver.invalid == [(ORG_A, "openai", 4)]
    assert len(factory.client_cache) == 0
    assert factory._chat_providers["openai"].requests == []  # type: ignore[attr-defined]


@pytest.mark.usefixtures("enabled")
async def test_other_errors_do_not_mark_the_key_invalid(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        await provider.complete(_req())
        built["key-a"].chat.fail = ProviderUnavailableError("down")
        with pytest.raises(ProviderUnavailableError):
            await provider.complete(_req())
    assert resolver.invalid == []
    assert len(factory.client_cache) == 1


@pytest.mark.usefixtures("enabled")
async def test_one_org_failing_key_does_not_open_the_breaker_for_others(
    built: dict[str, OrgProviderClients], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "llm_breaker_failure_threshold", 2)
    registry = BreakerRegistry()
    monkeypatch.setattr("app.domains.ai.providers.resilience.breaker_registry", registry)
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    resolver.keys[ORG_B] = {"openai": (1, "key-b")}
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        await provider.complete(_req())
        built["key-a"].chat.fail = ProviderUnavailableError("down")
        for _ in range(2):
            with pytest.raises(ProviderUnavailableError):
                await provider.complete(_req())
        with pytest.raises(BreakerOpenError):
            await provider.complete(_req())
    with tenant_context_scope(ORG_B):
        assert (await provider.complete(_req())).content == "key-b"
    # Org C on the platform key has its own (shared platform) breaker, still closed.
    with tenant_context_scope(uuid4()):
        assert (await provider.complete(_req())).content == "platform"
    assert registry.get("openai", "gpt-x", str(ORG_A)).state.name == "open"
    assert registry.get("openai", "gpt-x").state.name == "closed"
    # The org breaker's transition counts under scope="organization", not the platform.
    assert _transitions("openai", "gpt-x", "open", "organization") >= 1
    registry.reset()


def _transitions(provider: str, model: str, state: str, scope: str) -> float:
    from app.core.metrics import LLM_BREAKER_TRANSITIONS_TOTAL

    wanted = {"provider": provider, "model": model, "state": state, "scope": scope}
    return sum(
        sample.value
        for metric in LLM_BREAKER_TRANSITIONS_TOTAL.collect()
        for sample in metric.samples
        if sample.name.endswith("_total") and sample.labels == wanted
    )


# --- streaming ------------------------------------------------------------------------------


@pytest.mark.usefixtures("enabled")
async def test_streams_through_the_org_key_and_reports_auth_failures(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        chunks = [chunk async for chunk in provider.stream(_req())]  # type: ignore[attr-defined]
        assert [c.text_delta for c in chunks] == ["key-a"]
        built["key-a"].chat.fail = ProviderAuthenticationError("rejected")
        with pytest.raises(ProviderAuthenticationError):
            async for _ in provider.stream(_req()):  # type: ignore[attr-defined]
                pass
    assert resolver.invalid == [(ORG_A, "openai", 1)]


@pytest.mark.usefixtures("enabled")
async def test_routed_provider_streams_standalone(built: dict[str, OrgProviderClients]) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    routed = unwrap(factory.get_chat_provider())
    with tenant_context_scope(ORG_A):
        chunks = [chunk async for chunk in routed.stream(_req())]
        assert chunks[0].text_delta == "key-a"
        built["key-a"].chat.fail = ProviderAuthenticationError("rejected")
        with pytest.raises(ProviderAuthenticationError):
            await routed.complete(_req())
        with pytest.raises(ProviderNotConfiguredError):
            # The fake resolver forgets nothing, but a real one refuses an invalid key:
            resolver.states[ORG_A] = OrgProviderResolutionState(own_keys_only=True)
            resolver.keys.pop(ORG_A)
            [chunk async for chunk in routed.stream(_req())]
    # A platform target without ``stream`` answers as one chunk.
    anthropic = unwrap(factory.get_chat_provider("anthropic"))
    with tenant_context_scope(ORG_B):
        chunks = [chunk async for chunk in anthropic.stream(_req())]
    assert [c.text_delta for c in chunks] == ["platform-anthropic"]
    assert anthropic._model_name == settings.anthropic_llm_model


@pytest.mark.usefixtures("enabled")
async def test_routed_stream_reports_errors_from_a_non_streaming_target(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"anthropic": (1, "key-anth")}
    routed = unwrap(factory.get_chat_provider("anthropic"))
    with tenant_context_scope(ORG_A):
        await routed.complete(_req())
        built["key-anth"] = OrgProviderClients(
            chat=FakeChat("x", fail=ProviderAuthenticationError("no")), embedding=None
        )
        factory.client_cache.put(
            (ORG_A, "anthropic", _row_id(ORG_A, "anthropic", "key-anth"), 1),
            built["key-anth"],
        )
        with pytest.raises(ProviderAuthenticationError):
            [chunk async for chunk in routed.stream(_req())]
    assert resolver.invalid == [(ORG_A, "anthropic", 1)]


# --- embeddings -----------------------------------------------------------------------------


@pytest.mark.usefixtures("enabled")
async def test_embedding_org_key_errors(built: dict[str, OrgProviderClients]) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"anthropic": (1, "key-anth"), "openai": (1, "key-a")}
    with tenant_context_scope(ORG_A):
        with pytest.raises(UnsupportedCapabilityError):
            await factory.get_embedding_provider("anthropic").embed(
                EmbeddingRequest(texts=["t"], model="m")
            )
        embed = factory.get_embedding_provider("openai")
        await embed.embed(EmbeddingRequest(texts=["t"], model="m"))
        built["key-a"].embedding.fail = ProviderAuthenticationError("rejected")  # type: ignore[union-attr]
        with pytest.raises(ProviderAuthenticationError):
            await embed.embed(EmbeddingRequest(texts=["t"], model="m"))
    assert resolver.invalid == [(ORG_A, "openai", 1)]


# --- building org clients -------------------------------------------------------------------


def test_build_org_clients_put_the_org_key_in_each_sdk_client() -> None:
    from app.domains.ai.providers.factory import build_org_clients

    factory = ProviderFactory()
    openai = build_org_clients(factory, "openai", "sk-org-openai")
    assert openai.chat._client.api_key == "sk-org-openai"
    assert openai.embedding._client.api_key == "sk-org-openai"
    anthropic = build_org_clients(factory, "anthropic", "sk-ant-org")
    assert anthropic.chat._client.api_key == "sk-ant-org"
    assert anthropic.embedding is None
    gemini = build_org_clients(factory, "gemini", "AIza-org")
    assert gemini.chat._client is gemini.embedding._client
    assert gemini.chat._client._api_client.api_key == "AIza-org"
    with pytest.raises(Exception, match="No organization key support"):
        build_org_clients(factory, "local", "x")


async def test_org_clients_reuse_a_client_built_while_loading() -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (3, "key-a")}
    ready = OrgProviderClients(chat=FakeChat("ready"), embedding=None)
    row = _row_id(ORG_A, "openai", "key-a")

    original = resolver.load_secret

    async def load_and_race(ctx: ProviderContext, credential: ResolvedCredential) -> Any:
        factory.client_cache.put((ORG_A, "openai", row, 3), ready)
        return await original(ctx, credential)

    resolver.load_secret = load_and_race  # type: ignore[method-assign]
    stale = ResolvedCredential(
        "openai", CredentialSource.organization, credential_id=row, version=2
    )
    clients, used = await factory.org_clients(ProviderContext(ORG_A), stale)
    assert clients is ready
    assert used.version == 3 and used.credential_id == row and used.secret is None
    # Without a version (never cached) the secret is loaded too.
    resolver.load_secret = original  # type: ignore[method-assign]
    clients, _ = await factory.org_clients(
        ProviderContext(ORG_A), ResolvedCredential("openai", CredentialSource.organization)
    )
    assert clients is ready


async def test_org_clients_without_a_row_id_are_built_per_call(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    original = resolver.load_secret

    async def no_id(ctx: ProviderContext, credential: ResolvedCredential) -> ResolvedCredential:
        loaded = await original(ctx, credential)
        return ResolvedCredential(
            loaded.provider, loaded.source, version=loaded.version, secret=loaded.secret
        )

    resolver.load_secret = no_id  # type: ignore[method-assign]
    clients, used = await factory.org_clients(
        ProviderContext(ORG_A), ResolvedCredential("openai", CredentialSource.organization)
    )
    assert clients is built["key-a"] and used.credential_id is None and used.secret is None
    assert len(factory.client_cache) == 0


@pytest.mark.usefixtures("enabled")
async def test_a_new_key_at_the_same_version_never_reuses_the_revoked_client(
    built: dict[str, OrgProviderClients],
) -> None:
    """R11-07 regression: revoke a key and add a new one (both version 1) with no call in
    between. The new key answers, and an auth failure on the old client cannot mark the
    new row invalid."""
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-old")}
    provider = factory.get_chat_provider("openai")
    routed = unwrap(provider)
    old_id = _row_id(ORG_A, "openai", "key-old")
    new_id = _row_id(ORG_A, "openai", "key-new")
    with tenant_context_scope(ORG_A):
        assert (await provider.complete(_req())).content == "key-old"
        in_flight = await routed.prepare_call(_req())  # a call on the old key, still running
        # Revoke and create: a new row, again at version 1; no call in between.
        resolver.keys[ORG_A] = {"openai": (1, "key-new")}
        assert (await provider.complete(_req())).content == "key-new"
    assert len(factory.client_cache) == 1  # the revoked key's client was evicted
    assert resolver.loads == [(ORG_A, "openai"), (ORG_A, "openai")]
    # The cached client hands back its own credential id and version.
    _, used = await factory.org_clients(
        ProviderContext(ORG_A),
        ResolvedCredential(
            "openai", CredentialSource.organization, credential_id=new_id, version=1
        ),
    )
    assert used.credential_id == new_id and used.version == 1
    assert len(resolver.loads) == 2

    # The provider rejects the old key: only the old row is named, never the new one.
    await in_flight.notify_error(ProviderAuthenticationError("revoked"))
    assert resolver.invalid_ids == [old_id]


# --- small pieces ---------------------------------------------------------------------------


async def test_prepared_call_hook_never_raises() -> None:
    async def broken(exc: BaseException) -> None:
        raise RuntimeError("hook failed")

    prepared = PreparedCall(target=None, request=None, on_error=broken)
    await prepared.notify_error(ValueError("x"))
    calls: list[BaseException] = []

    async def record(exc: BaseException) -> None:
        calls.append(exc)

    await PreparedCall(target=None, request=None, on_error=record).notify_error(KeyboardInterrupt())
    await PreparedCall(target=None, request=None).notify_error(ValueError("x"))
    assert calls == []


def test_client_cache_ttl_size_and_drop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "provider_client_cache_max_size", 2)
    monkeypatch.setattr(settings, "provider_client_cache_ttl_seconds", 10)
    now = [0.0]
    cache = ProviderClientCache(clock=lambda: now[0])
    one = OrgProviderClients(chat=1, embedding=None)
    k1, k2 = uuid4(), uuid4()
    cache.put((ORG_A, "openai", k1, 1), one)
    cache.put((ORG_A, "gemini", k1, 1), one)
    assert cache.get((ORG_A, "openai", k1, 1)) is one
    cache.put((ORG_B, "openai", k1, 1), one)  # evicts the least recently used (gemini)
    assert cache.get((ORG_A, "gemini", k1, 1)) is None
    assert len(cache) == 2
    # Another credential of the same organization and provider replaces the entry.
    cache.put((ORG_A, "openai", k2, 1), one)
    assert cache.get((ORG_A, "openai", k1, 1)) is None
    assert len(cache) == 2
    now[0] = 11.0
    assert cache.get((ORG_A, "openai", k2, 1)) is None
    assert cache.drop(ORG_B) == 1
    cache.put((ORG_A, "openai", k1, 1), one)
    cache.clear()
    assert len(cache) == 0


def test_errors_are_generic() -> None:
    assert str(ProviderNotConfiguredError("credential_invalid")) == "provider_not_configured"
    assert str(ProviderContextMismatchError()) == "provider_context_mismatch"


async def test_proxy_prepares_through_the_routed_provider(
    monkeypatch: pytest.MonkeyPatch, enabled: None, built: dict[str, OrgProviderClients]
) -> None:
    from app.application.chat.pipeline import provider_proxies

    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    monkeypatch.setattr(provider_proxies, "default_provider_factory", factory)
    proxy = provider_proxies._ChatCompletionProviderProxy(lambda: None)
    with tenant_context_scope(ORG_A):
        prepared = await proxy.prepare_call(_req())
    assert prepared.breaker_scope == str(ORG_A)
    assert prepared.target is built["key-a"].chat
    # An injected client (tests) or a provider without routing answers itself.
    injected = provider_proxies._ChatCompletionProviderProxy(lambda: object())
    assert (await injected.prepare_call(_req())).target is injected
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    plain = provider_proxies._ChatCompletionProviderProxy(lambda: None)
    assert (await plain.prepare_call(_req())).target is plain


def test_diagnostics_classify_resolution_errors_safely() -> None:
    from app.domains.ai.providers.errors import ProviderNotAllowedError
    from app.interfaces.http.model_provider_diagnostics import _classify_probe_error

    code, message = _classify_probe_error(ProviderNotConfiguredError("credential_invalid"))
    assert code == "configuration_error" and "credential_invalid" not in message
    code, message = _classify_probe_error(
        ProviderNotAllowedError("provider_not_allowed: provider 'openai' ...")
    )
    assert code == "configuration_error" and "openai" not in message


@pytest.mark.usefixtures("enabled")
async def test_revoked_or_refused_keys_drop_their_clients(
    built: dict[str, OrgProviderClients],
) -> None:
    factory, resolver = _factory()
    resolver.keys[ORG_A] = {"openai": (1, "key-a")}
    provider = factory.get_chat_provider()
    with tenant_context_scope(ORG_A):
        await provider.complete(_req())
        assert len(factory.client_cache) == 1
        resolver.keys.pop(ORG_A)  # revoked: the platform key answers, the client is dropped
        assert (await provider.complete(_req())).content == "platform"
        assert len(factory.client_cache) == 0
        resolver.keys[ORG_A] = {"openai": (2, "key-a2")}
        await provider.complete(_req())
        resolver.keys.pop(ORG_A)
        resolver.states[ORG_A] = OrgProviderResolutionState(own_keys_only=True)
        with pytest.raises(ProviderNotConfiguredError):
            await provider.complete(_req())
    assert len(factory.client_cache) == 0
    factory.client_cache.put((ORG_B, "openai", _row_id(ORG_B, "openai", "k"), 1), built["key-a"])
    assert factory.drop_org_clients(ORG_B) == 1
