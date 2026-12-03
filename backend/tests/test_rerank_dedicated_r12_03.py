"""R12-03: rerank profile, score cache, dedicated reranker path, and listwise early exit."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from chat_aux_support import ask_aux_questions, install_chat_provider
from chat_b2_support import install_fake_redis
from chat_golden_providers import RecordingChatProvider
from httpx import AsyncClient
from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession
from test_ai_profile_service_cov2 import _upsert
from test_chat_query_api import chat_query_client  # noqa: F401  (pytest fixture re-export)

from app.clients import redis_client as redis_module
from app.core import cache
from app.core.cache import OrgScope
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.domains.ai.profile import service
from app.domains.ai.profile.rerank_profile import (
    env_default_rerank_profile,
    resolve_rerank_profile_cached,
)
from app.domains.ai.profile.schemas import (
    ProfileSource,
    ResolvedTaskProfile,
    TaskType,
    ValidateProfileRequest,
)
from app.domains.ai.providers.context import CredentialSource
from app.domains.ai.providers.errors import (
    ProviderAuthenticationError,
    ProviderNotAllowedError,
    ProviderNotConfiguredError,
)
from app.domains.ai.providers.protocols import RerankRequest, RerankResponse
from app.domains.ai.providers.rerank.factory import RerankRoute
from app.domains.chat.services import rerank_dedicated
from app.domains.chat.services.rerank_dedicated import (
    NAMESPACE_RERANK_SCORE,
    rerank_score_key,
    score_with_dedicated_reranker,
)
from app.domains.chat.services.rerank_service import RerankCandidate, RerankService
from app.models import Organization
from app.models.governance import OrganizationGovernancePolicy
from tests.redis_fakes import BrokenRedis

_FLOAT = TypeAdapter(float)


@pytest.fixture(autouse=True)
def _rerank_endpoints(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both dedicated adapters have an endpoint unless a test removes it."""
    monkeypatch.setattr(settings, "rerank_api_url", "https://rerank.example.com/v1/rerank")
    monkeypatch.setattr(settings, "rerank_local_url", "http://tei:8080/rerank")


@pytest_asyncio.fixture
async def two_orgs(db_session: AsyncSession) -> tuple[UUID, UUID]:
    first = Organization(name="rr-a", slug=f"rr-a-{uuid4().hex[:6]}")
    second = Organization(name="rr-b", slug=f"rr-b-{uuid4().hex[:6]}")
    db_session.add_all([first, second])
    await db_session.flush()
    return first.id, second.id


class _FakeRerank:
    """Scores each document by a fixed table; records the documents it was asked about."""

    def __init__(self, table: dict[str, float], *, error: Exception | None = None) -> None:
        self.table = table
        self.error = error
        self.calls: list[RerankRequest] = []
        self.short = False

    async def rerank(self, request: RerankRequest) -> RerankResponse:
        self.calls.append(request)
        if self.error is not None:
            raise self.error
        scores = [self.table.get(doc, 0.0) for doc in request.documents]
        if self.short:
            scores = scores[:-1]
        return RerankResponse(scores=scores, model="cross-1", latency_ms=1, prompt_tokens=11)


def _builder(
    provider: _FakeRerank, *, source: CredentialSource = CredentialSource.platform
) -> Callable[..., Awaitable[RerankRoute]]:
    async def build(adapter: str, *, organization_id: UUID, model_name: str = "") -> RerankRoute:
        return RerankRoute(
            provider=provider,
            adapter=adapter,
            provider_key="local" if adapter == "local" else "rerank",
            model_name=model_name or "cross-1",
            credential_source=source,
            credential_id=uuid4() if source is CredentialSource.organization else None,
            credential_version=1,
        )

    return build


def _profile(adapter: str, model: str = "cross-1") -> ResolvedTaskProfile:
    return ResolvedTaskProfile(
        task_type=TaskType.rerank,
        provider_type=adapter,
        base_model=model,
        json_mode=False,
        streaming=False,
        source=ProfileSource.org_profile,
        version=1,
    )


CANDIDATES = [
    RerankCandidate(key="c1", text="alpha text", similarity_score=0.9, original_rank=1),
    RerankCandidate(key="c2", text="beta text", similarity_score=0.8, original_rank=2),
    RerankCandidate(key="c3", text="gamma text", similarity_score=0.7, original_rank=3),
]
TABLE = {"alpha text": 0.1, "beta text": 0.95, "gamma text": 0.5}


# ---------------------------------------------------------------------------
# Rerank profile
# ---------------------------------------------------------------------------


def test_env_default_profile_follows_the_default_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_default_model_name", " gpt-rerank ")
    default = env_default_rerank_profile()
    assert (default.provider_type, default.base_model) == ("llm_listwise", "gpt-rerank")
    assert service._env_default_for_task(TaskType.rerank) == default
    monkeypatch.setattr(settings, "rerank_default_adapter", "api")
    monkeypatch.setattr(settings, "rerank_api_model", "rr-api")
    assert env_default_rerank_profile().base_model == "rr-api"
    monkeypatch.setattr(settings, "rerank_default_adapter", "local")
    monkeypatch.setattr(settings, "rerank_local_model", "bge")
    assert env_default_rerank_profile().base_model == "bge"


def test_rerank_profiles_validate_the_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_local_llm_profiles", False)

    def check(provider: str) -> list[str]:
        request = ValidateProfileRequest(
            task_type=TaskType.rerank, provider_type=provider, base_model="m"
        )
        return [issue.code for issue in service.validate_profile(request).issues]

    assert check("api") == [] and check("llm_listwise") == []
    # The local LLM flag does not gate the self-hosted reranker.
    assert check("local") == []
    assert check("openai") == ["rerank_adapter_invalid"]

    # An adapter without an endpoint in this deployment is refused.
    missing = ["rerank_endpoint_not_configured"]
    monkeypatch.setattr(settings, "rerank_local_url", None)
    assert check("local") == missing
    monkeypatch.setattr(settings, "rerank_api_url", None)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    assert check("api") == missing
    # With organization keys on, the organization's own key URL may serve it.
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    assert check("api") == [] and check("llm_listwise") == []


def test_hosted_rerank_api_is_a_cloud_provider_for_governance() -> None:
    from app.domains.admin.schemas.governance import ProviderSecurityPolicy

    with pytest.raises(ProviderNotAllowedError):
        service.check_provider_key_governance(
            "rerank", ProviderSecurityPolicy(local_only_mode=True)
        )


@pytest.mark.asyncio
async def test_resolve_profile_per_organization_and_policy(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID]
) -> None:
    org_a, org_b = two_orgs
    # Without a profile: the default adapter.
    default = await resolve_rerank_profile_cached(db_session, organization_id=org_a)
    assert default.provider_type == "llm_listwise"

    await _upsert(
        db_session, org_a, task_type=TaskType.rerank, provider_type="api", base_model="rr-org"
    )
    resolved_a = await resolve_rerank_profile_cached(db_session, organization_id=org_a)
    assert (resolved_a.provider_type, resolved_a.base_model) == ("api", "rr-org")
    # Another organization does not see org A's choice.
    resolved_b = await resolve_rerank_profile_cached(db_session, organization_id=org_b)
    assert resolved_b.provider_type == "llm_listwise"

    # Local-only mode keeps org A's document text away from the hosted API.
    db_session.add(OrganizationGovernancePolicy(organization_id=org_a, local_only_mode=True))
    await db_session.flush()
    blocked = await resolve_rerank_profile_cached(db_session, organization_id=org_a)
    assert blocked.provider_type == "llm_listwise"


@pytest.mark.asyncio
async def test_resolve_profile_caches_the_provider_policy(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    org_a, org_b = two_orgs
    await _upsert(
        db_session, org_a, task_type=TaskType.rerank, provider_type="api", base_model="rr-org"
    )
    db_session.add(OrganizationGovernancePolicy(organization_id=org_a, local_only_mode=True))
    await db_session.flush()
    install_fake_redis(monkeypatch)
    loads: list[UUID] = []
    real_load = service._load_provider_policy

    async def counting_load(db: AsyncSession, organization_id: UUID) -> Any:
        loads.append(organization_id)
        return await real_load(db, organization_id)

    monkeypatch.setattr(service, "_load_provider_policy", counting_load)

    # The warm path reads the policy from the organization's cache, not the database.
    for _ in range(3):
        resolved = await resolve_rerank_profile_cached(db_session, organization_id=org_a)
        assert resolved.provider_type == "llm_listwise"
    assert loads == [org_a]
    # The listwise default needs no policy read at all.
    await resolve_rerank_profile_cached(db_session, organization_id=org_b)
    assert loads == [org_a]


@pytest.mark.asyncio
async def test_effective_policy_shows_the_reranker_chat_uses(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID]
) -> None:
    org_a, org_b = two_orgs
    for org in (org_a, org_b):
        await _upsert(
            db_session, org, task_type=TaskType.rerank, provider_type="api", base_model="rr"
        )
    db_session.add(OrganizationGovernancePolicy(organization_id=org_a, local_only_mode=True))
    await db_session.flush()

    def rerank_of(policy: Any) -> ResolvedTaskProfile:
        return next(p for p in policy.profiles if p.task_type == TaskType.rerank)

    blocked = rerank_of(await service.resolve_effective_policy(db_session, organization_id=org_a))
    assert blocked.provider_type == "llm_listwise"
    allowed = rerank_of(await service.resolve_effective_policy(db_session, organization_id=org_b))
    assert (allowed.provider_type, allowed.base_model) == ("api", "rr")


@pytest.mark.asyncio
async def test_resolve_profile_local_allow_list_and_stale_rows(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID]
) -> None:
    org_a, org_b = two_orgs
    await _upsert(
        db_session, org_a, task_type=TaskType.rerank, provider_type="local", base_model="bge"
    )
    assert (await resolve_rerank_profile_cached(db_session, organization_id=org_a)).base_model == (
        "bge"
    )
    db_session.add(
        OrganizationGovernancePolicy(organization_id=org_a, allowed_provider_profiles_json=["x"])
    )
    await db_session.flush()
    resolved = await resolve_rerank_profile_cached(db_session, organization_id=org_a)
    assert resolved.provider_type == "llm_listwise"

    # A row naming no adapter (written before validation existed) falls back to listwise.
    await _upsert(
        db_session, org_b, task_type=TaskType.rerank, provider_type="openai", base_model="m"
    )
    assert (
        await resolve_rerank_profile_cached(db_session, organization_id=org_b)
    ).provider_type == ("llm_listwise")
    await _upsert(
        db_session, org_b, task_type=TaskType.rerank, provider_type="llm_listwise", base_model="m"
    )
    listwise = await resolve_rerank_profile_cached(db_session, organization_id=org_b)
    assert (listwise.provider_type, listwise.source) == ("llm_listwise", ProfileSource.org_profile)


@pytest.mark.asyncio
async def test_profiles_without_an_endpoint_resolve_to_listwise(
    db_session: AsyncSession, two_orgs: tuple[UUID, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    org_a, org_b = two_orgs
    await _upsert(
        db_session, org_a, task_type=TaskType.rerank, provider_type="local", base_model="bge"
    )
    await _upsert(
        db_session, org_b, task_type=TaskType.rerank, provider_type="api", base_model="rr"
    )
    monkeypatch.setattr(settings, "rerank_local_url", None)
    monkeypatch.setattr(settings, "rerank_api_url", None)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", False)
    for org in (org_a, org_b):
        resolved = await resolve_rerank_profile_cached(db_session, organization_id=org)
        assert resolved.provider_type == "llm_listwise"
        effective = await service.resolve_effective_policy(db_session, organization_id=org)
        rerank = next(p for p in effective.profiles if p.task_type == TaskType.rerank)
        assert rerank.provider_type == "llm_listwise"

    # Organization keys on: the hosted adapter stays, its key's URL may serve it.
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    resolved = await resolve_rerank_profile_cached(db_session, organization_id=org_b)
    assert (resolved.provider_type, resolved.base_model) == ("api", "rr")


# ---------------------------------------------------------------------------
# Batch cache
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_batch_cache_round_trip_and_version_bump(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = install_fake_redis(monkeypatch)
    scope = OrgScope(uuid4())
    version, hits = await read_many(scope=scope, namespace="ns", key_ids=["a", "b"], adapter=_FLOAT)
    assert version is not None and hits == {}
    await write_many(
        scope=scope, version=version, namespace="ns", values={"a": 0.5}, ttl=60, adapter=_FLOAT
    )
    again, hits = await read_many(
        scope=scope, namespace="ns", key_ids=["a", "b", "a"], adapter=_FLOAT
    )
    assert again == version and hits == {"a": 0.5}
    assert "MGET" in redis.commands

    # Empty reads return the version only; a corrupt value reads as a miss.
    assert await read_many(scope=scope, namespace="ns", key_ids=[], adapter=_FLOAT) == (
        version,
        {},
    )
    await redis.set(cache.value_key(scope, version, "ns", "b"), "not-a-float")
    assert (await read_many(scope=scope, namespace="ns", key_ids=["b"], adapter=_FLOAT))[1] == {}

    # Bumping the organization's version orphans every value.
    await redis.incr(cache.version_key("org", scope.scope_id))
    assert (await read_many(scope=scope, namespace="ns", key_ids=["a"], adapter=_FLOAT))[1] == {}


@pytest.mark.asyncio
async def test_batch_cache_falls_back_on_every_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    scope = OrgScope(uuid4())

    async def read() -> tuple[int | None, dict[str, float]]:
        return await read_many(scope=scope, namespace="ns", key_ids=["a"], adapter=_FLOAT)

    monkeypatch.setattr(settings, "cache_enabled", False)
    assert await read() == (None, {})
    monkeypatch.setattr(settings, "cache_enabled", True)
    monkeypatch.setattr(redis_module, "redis_client", None)
    assert await read() == (None, {})
    monkeypatch.setattr(redis_module, "redis_client", BrokenRedis())
    assert await read() == (None, {})

    redis = install_fake_redis(monkeypatch)
    version, _ = await read()

    async def broken_mget(keys: list[str]) -> list[str | None]:
        raise ConnectionError("down")

    monkeypatch.setattr(redis, "mget", broken_mget)
    assert await read() == (version, {})

    async def broken_set(*args: Any, **kwargs: Any) -> None:
        raise ConnectionError("down")

    monkeypatch.setattr(redis, "set", broken_set)
    await write_many(
        scope=scope, version=version, namespace="ns", values={"a": 1.0}, ttl=5, adapter=_FLOAT
    )
    # No version, nothing to write, or no value client: nothing happens.
    await write_many(
        scope=scope, version=None, namespace="ns", values={"a": 1.0}, ttl=5, adapter=_FLOAT
    )
    await write_many(scope=scope, version=version, namespace="ns", values={}, ttl=5, adapter=_FLOAT)
    monkeypatch.setattr(redis_module, "redis_client", None)
    await write_many(
        scope=scope, version=version, namespace="ns", values={"a": 1.0}, ttl=5, adapter=_FLOAT
    )


# ---------------------------------------------------------------------------
# Dedicated reranker runner
# ---------------------------------------------------------------------------


def test_score_key_hides_text_and_separates_every_part() -> None:
    base = {
        "adapter": "api",
        "model": "m",
        "endpoint": "https://rerank.example.com/v1/rerank",
        "query": "q",
        "chunk_id": "c",
        "text": "secret words",
    }
    key = rerank_score_key(**base)
    assert len(key) == 64 and "secret" not in key and "q" != key
    assert "example" not in key
    for change in (
        {"adapter": "local"},
        {"model": "n"},
        # The organization key's own URL never reuses the platform endpoint's scores.
        {"endpoint": "https://own.example.com/rerank"},
        {"query": "q2"},
        {"chunk_id": "d"},
        {"text": "changed words"},
    ):
        assert rerank_score_key(**{**base, **change}) != key


@pytest.mark.asyncio
async def test_miss_then_hit_calls_the_provider_once(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", True)
    provider = _FakeRerank(TABLE)
    org = uuid4()
    pairs = [(c.key, c.text) for c in CANDIDATES]

    async def score() -> rerank_dedicated.DedicatedRerankOutcome:
        return await score_with_dedicated_reranker(
            query="leave policy",
            candidates=pairs,
            adapter="local",
            model_name="",
            organization_id=org,
            timeout_seconds=1.0,
            route_builder=_builder(provider),
        )

    first = await score()
    assert first.scores == {"c1": 0.1, "c2": 0.95, "c3": 0.5}
    assert (first.cache_hits, first.called_provider, first.prompt_tokens) == (0, True, 11)
    assert first.usage is not None and first.usage.provider_key == "local"
    second = await score()
    assert second.scores == first.scores
    assert (second.cache_hits, second.called_provider, second.usage) == (3, False, None)
    assert len(provider.calls) == 1

    # A changed chunk (new hash) misses; only it goes to the provider.
    pairs[2] = ("c3", "gamma text v2")
    provider.table["gamma text v2"] = 0.3
    third = await score()
    assert third.cache_hits == 2 and provider.calls[-1].documents == ["gamma text v2"]
    assert third.scores is not None and third.scores["c3"] == 0.3


@pytest.mark.isolation
@pytest.mark.asyncio
async def test_cached_scores_never_cross_organizations(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = install_fake_redis(monkeypatch)
    provider = _FakeRerank(TABLE)
    org_a, org_b = uuid4(), uuid4()
    pairs = [(c.key, c.text) for c in CANDIDATES]
    for org in (org_a, org_b):
        outcome = await score_with_dedicated_reranker(
            query="q",
            candidates=pairs,
            adapter="api",
            model_name="m",
            organization_id=org,
            timeout_seconds=1.0,
            route_builder=_builder(provider),
        )
        assert outcome.cache_hits == 0 and outcome.called_provider
    assert len(provider.calls) == 2
    keys = [key for key in redis.keyspace.strings if f":{NAMESPACE_RERANK_SCORE}:" in key]
    assert len(keys) == 6
    assert {str(org_a), str(org_b)} == {key.split(":org:")[1].split(":")[0] for key in keys}
    assert not any("alpha" in key or key.endswith(":q") for key in keys)


@pytest.mark.asyncio
async def test_cache_disabled_always_calls_the_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)
    provider = _FakeRerank(TABLE)
    for _ in range(2):
        await score_with_dedicated_reranker(
            query="q",
            candidates=[("c1", "alpha text")],
            adapter="api",
            model_name="m",
            organization_id=uuid4(),
            timeout_seconds=1.0,
            route_builder=_builder(provider),
        )
    assert len(provider.calls) == 2


@pytest.mark.asyncio
async def test_route_failures_return_a_safe_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    async def not_configured(*args: Any, **kwargs: Any) -> RerankRoute:
        raise ProviderNotConfiguredError("no_credential")

    async def not_allowed(*args: Any, **kwargs: Any) -> RerankRoute:
        raise ProviderNotAllowedError("provider_not_allowed: local_only_mode")

    for builder, reason in (
        (not_configured, "provider_not_configured"),
        (not_allowed, "ProviderNotAllowedError"),
    ):
        outcome = await score_with_dedicated_reranker(
            query="q",
            candidates=[("c1", "t")],
            adapter="api",
            model_name="",
            organization_id=uuid4(),
            timeout_seconds=1.0,
            route_builder=builder,
        )
        assert outcome.scores is None and outcome.fallback_reason == reason
        assert outcome.provider_key is None


@pytest.mark.asyncio
async def test_provider_failures_fall_back_and_report_rejected_org_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)
    reported: list[RerankRoute] = []

    async def report(organization_id: UUID, route: RerankRoute) -> None:
        reported.append(route)

    monkeypatch.setattr(rerank_dedicated, "report_auth_failure", report)

    async def run(provider: _FakeRerank, **kwargs: Any) -> Any:
        return await score_with_dedicated_reranker(
            query="q",
            candidates=[("c1", "alpha text"), ("c2", "beta text")],
            adapter="api",
            model_name="m",
            organization_id=uuid4(),
            timeout_seconds=kwargs.get("timeout", 1.0),
            route_builder=_builder(
                provider, source=kwargs.get("source", CredentialSource.platform)
            ),
        )

    rejected = await run(
        _FakeRerank(TABLE, error=ProviderAuthenticationError("rejected")),
        source=CredentialSource.organization,
    )
    assert rejected.scores is None and rejected.fallback_reason == "ProviderAuthenticationError"
    assert rejected.called_provider and len(reported) == 1

    class _Slow(_FakeRerank):
        async def rerank(self, request: RerankRequest) -> RerankResponse:
            await asyncio.sleep(1)
            return await super().rerank(request)

    slow = await run(_Slow(TABLE), timeout=0.01)
    assert slow.fallback_reason == "timeout"

    short = _FakeRerank(TABLE)
    short.short = True
    mismatched = await run(short)
    assert mismatched.fallback_reason == "InvalidProviderResponseError"


@pytest.mark.asyncio
async def test_successful_calls_record_the_keys_use(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", True)
    used: list[tuple[UUID, CredentialSource]] = []

    async def report(organization_id: UUID, route: RerankRoute) -> None:
        used.append((organization_id, route.credential_source))

    monkeypatch.setattr(rerank_dedicated, "report_success", report)
    org = uuid4()

    async def run(provider: _FakeRerank) -> rerank_dedicated.DedicatedRerankOutcome:
        return await score_with_dedicated_reranker(
            query="q",
            candidates=[("c1", "alpha text")],
            adapter="api",
            model_name="m",
            organization_id=org,
            timeout_seconds=1.0,
            route_builder=_builder(provider, source=CredentialSource.organization),
        )

    assert (await run(_FakeRerank(TABLE))).called_provider
    assert used == [(org, CredentialSource.organization)]
    # A cache hit makes no call, so it records nothing.
    assert not (await run(_FakeRerank(TABLE))).called_provider
    # A failed call records nothing either.
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)
    failed = await run(_FakeRerank(TABLE, error=ProviderNotConfiguredError("x")))
    assert failed.called_provider and failed.scores is None
    assert len(used) == 1
    # Nor does a response without one score per candidate.
    short = _FakeRerank(TABLE)
    short.short = True
    malformed = await run(short)
    assert malformed.fallback_reason == "InvalidProviderResponseError"
    assert len(used) == 1


# ---------------------------------------------------------------------------
# RerankService: dedicated path and listwise early exit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_service_ranks_with_the_dedicated_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)
    provider = _FakeRerank(TABLE)
    monkeypatch.setattr(rerank_dedicated, "build_rerank_route", _builder(provider))
    llm = RecordingChatProvider(responders={})
    service_ = RerankService(provider_factory=_Factory(llm))

    result = await service_.rerank(
        query="  leave policy  ",
        candidates=list(CANDIDATES),
        enabled=True,
        final_top_k=2,
        rerank_profile=_profile("local", "bge"),
        organization_id=uuid4(),
        settings_override=None,
    )

    assert [c.key for c in result.candidates] == ["c2", "c3"]
    assert [c.rerank_score for c in result.candidates] == [0.95, 0.5]
    assert [c.final_rank for c in result.candidates] == [1, 2]
    diag = result.diagnostics
    assert (diag.adapter, diag.provider_key, diag.model_name) == ("local", "local", "bge")
    assert (diag.batch_count, diag.prompt_tokens, diag.fallback_used) == (1, 11, False)
    assert len(diag.batch_usages) == 1 and llm.calls == []
    assert provider.calls[0].query == "leave policy"


@pytest.mark.asyncio
async def test_service_keeps_vector_order_when_the_dedicated_adapter_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)
    monkeypatch.setattr(settings, "rerank_default_candidate_chars", 128)
    provider = _FakeRerank(TABLE, error=ProviderAuthenticationError("no"))
    monkeypatch.setattr(rerank_dedicated, "build_rerank_route", _builder(provider))
    long_text = "x" * 500
    candidates = [*CANDIDATES, RerankCandidate("c4", long_text, 0.1, 4)]

    result = await RerankService().rerank(
        query="q",
        candidates=candidates,
        enabled=True,
        final_top_k=2,
        rerank_profile=_profile("api"),
        organization_id=uuid4(),
    )

    assert [c.key for c in result.candidates] == ["c1", "c2"]
    assert all(c.rerank_score is None for c in result.candidates)
    assert result.diagnostics.fallback_used
    assert result.diagnostics.fallback_reason == "ProviderAuthenticationError"
    assert result.diagnostics.batch_usages == ()
    # Candidate text is capped like the listwise reranker's.
    assert len(provider.calls[0].documents[-1]) == 128


@pytest.mark.asyncio
async def test_without_organization_or_with_listwise_the_llm_reranks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []

    async def builder(*args: Any, **kwargs: Any) -> RerankRoute:  # pragma: no cover
        called.append("dedicated")
        raise AssertionError("dedicated path must not run")

    monkeypatch.setattr(rerank_dedicated, "build_rerank_route", builder)
    llm = RecordingChatProvider(responders={})
    service_ = RerankService(provider_factory=_Factory(llm), default_provider_key="local")
    for profile, org in (
        (_profile("api"), None),
        (_profile("llm_listwise"), uuid4()),
        (None, uuid4()),
    ):
        result = await service_.rerank(
            query="q",
            candidates=list(CANDIDATES),
            enabled=True,
            final_top_k=2,
            rerank_profile=profile,
            organization_id=org,
        )
        assert result.diagnostics.adapter == "llm_listwise"
    assert called == [] and len(llm.calls) == 3


@pytest.mark.asyncio
async def test_listwise_early_exit_on_a_wide_score_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    llm = RecordingChatProvider(responders={})
    service_ = RerankService(provider_factory=_Factory(llm), default_provider_key="local")
    candidates = [
        RerankCandidate("c1", "a", 0.95, 1),
        RerankCandidate("c2", "b", 0.40, 2),
        RerankCandidate("c3", "c", 0.35, 3),
    ]

    async def run() -> Any:
        return await service_.rerank(
            query="q", candidates=list(candidates), enabled=True, final_top_k=2
        )

    # Off by default: the LLM runs.
    assert (await run()).diagnostics.skipped_reason is None and len(llm.calls) == 1
    monkeypatch.setattr(settings, "rerank_llm_early_exit_score_gap", 0.5)
    skipped = await run()
    assert skipped.diagnostics.skipped_reason == "score_gap" and len(llm.calls) == 1
    assert not skipped.diagnostics.fallback_used and skipped.diagnostics.batch_count == 0
    assert [c.key for c in skipped.candidates] == ["c1", "c2"]
    # A narrow gap still reranks.
    monkeypatch.setattr(settings, "rerank_llm_early_exit_score_gap", 0.6)
    assert (await run()).diagnostics.skipped_reason is None and len(llm.calls) == 2
    # One candidate: nothing to compare, the LLM still runs.
    single = await service_.rerank(
        query="q", candidates=candidates[:1], enabled=True, final_top_k=1
    )
    assert single.diagnostics.skipped_reason is None


class _Factory:
    def __init__(self, provider: Any) -> None:
        self.provider = provider

    def get_chat_provider(self, provider_key: str | None = None) -> Any:
        return self.provider


# ---------------------------------------------------------------------------
# Chat pipeline
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_chat_pipeline_uses_the_organizations_dedicated_reranker(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "rerank_default_adapter", "local")
    monkeypatch.setattr(settings, "rerank_local_url", "http://tei:8080/rerank")
    llm = RecordingChatProvider(responders={})
    install_chat_provider(monkeypatch, llm, provider_key="local")
    reranker = _FakeRerank({})
    monkeypatch.setattr(rerank_dedicated, "build_rerank_route", _builder(reranker))

    payloads, _ = await ask_aux_questions(
        client=chat_query_client, db_session=db_session, provider=llm
    )

    assert len(reranker.calls) == 2  # one per question
    assert all(kind != "rerank" for kind, _ in llm.calls)
    assert all(payload["answer"] for payload in payloads)
