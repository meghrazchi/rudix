"""R12-03: an organization rerank key whose base_url host left MODEL_PROVIDER_ALLOWED_HOSTS.

The real credential resolver re-checks the stored ``base_url`` when the key is loaded for a
call. Once the host is removed from the allowlist, the dedicated reranker never sends the
key (or any document text) there: the route fails with a safe reason and chat keeps the
vector order.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import Fernet
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai.providers import factory as provider_factory_module
from app.domains.ai.providers.context import CredentialSource
from app.domains.ai.providers.credential_resolver import CredentialResolver
from app.domains.ai.providers.errors import ProviderNotConfiguredError
from app.domains.ai.providers.rerank import factory as rerank_factory
from app.domains.ai.providers.rerank.http_adapter import HttpRerankProvider
from app.domains.chat.services.rerank_dedicated import score_with_dedicated_reranker
from app.domains.model_provider.repositories.credential_repository import (
    ProviderCredentialRepository,
)
from app.models.organization import Organization
from app.shared.crypto.credential_cipher import CredentialCipher

KEY = "rr-org-" + "Allowlist" * 4
HOST = "rerank-gateway.example.com"
URL = f"https://{HOST}/v1/rerank"


class _SessionFactory:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> _SessionFactory:
        return self

    async def __aenter__(self) -> AsyncSession:
        return self.session

    async def __aexit__(self, *_: Any) -> None:
        return None


@pytest.fixture(autouse=True)
def _settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        settings,
        "model_credential_encryption_keys",
        SecretStr(f"k1:{Fernet.generate_key().decode()}"),
    )
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", HOST)
    monkeypatch.setattr(settings, "feature_enable_org_model_credentials", True)
    monkeypatch.setattr(settings, "rerank_api_url", "https://platform.example.com/rerank")
    monkeypatch.setattr(settings, "rerank_api_model", "rr-api")
    monkeypatch.setattr(settings, "rerank_score_cache_enabled", False)


async def _org_with_rerank_key(db: AsyncSession) -> Organization:
    org = Organization(name="R1203", slug=f"r1203-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    payload = CredentialCipher.for_model_credentials().encrypt(KEY)
    await ProviderCredentialRepository().create(
        db,
        organization_id=org.id,
        provider="rerank",
        label="rerank",
        encrypted_secret=payload.ciphertext,
        encryption_key_id=payload.key_id,
        encryption_algorithm=payload.algorithm,
        secret_fingerprint=payload.fingerprint,
        secret_last4=KEY[-4:],
        base_url=URL,
        actor_user_id=None,
    )
    return org


def _record_requests(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.5}]})

    class _Mocked(HttpRerankProvider):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(rerank_factory, "HttpRerankProvider", _Mocked)
    return seen


async def test_org_rerank_key_is_refused_once_its_host_leaves_the_allowlist(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await _org_with_rerank_key(db_session)
    resolver = CredentialResolver(session_factory=_SessionFactory(db_session))
    monkeypatch.setattr(provider_factory_module.default_provider_factory, "_resolver", resolver)
    seen = _record_requests(monkeypatch)

    # Allowlisted: the call goes to the key's own URL with the organization key.
    route = await rerank_factory.build_rerank_route("api", organization_id=org.id)
    assert route.credential_source is CredentialSource.organization and route.endpoint == URL
    outcome = await score_with_dedicated_reranker(
        query="q",
        candidates=[("c1", "alpha")],
        adapter="api",
        model_name="",
        organization_id=org.id,
        timeout_seconds=1.0,
    )
    assert outcome.scores == {"c1": 0.5}
    assert str(seen[0].url) == URL
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"

    # The host leaves the allowlist: no route, and nothing is sent anywhere.
    monkeypatch.setattr(settings, "model_provider_allowed_hosts", "")
    with pytest.raises(ProviderNotConfiguredError) as caught:
        await rerank_factory.build_rerank_route("api", organization_id=org.id)
    assert caught.value.reason == "base_url_not_allowed"
    refused = await score_with_dedicated_reranker(
        query="q",
        candidates=[("c1", "alpha")],
        adapter="api",
        model_name="",
        organization_id=org.id,
        timeout_seconds=1.0,
    )
    assert refused.scores is None and not refused.called_provider
    assert refused.fallback_reason == "provider_not_configured"
    assert KEY not in str(refused) and HOST not in str(refused)
    assert len(seen) == 1
