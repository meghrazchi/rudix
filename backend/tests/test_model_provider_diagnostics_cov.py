"""Extra coverage for model provider diagnostics: error classification, local cards, audit."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch
from uuid import UUID

import pytest
from sqlalchemy import select

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.core.config import settings
from app.domains.ai.providers.errors import (
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.domains.ai.providers.factory import UnknownProviderError
from app.interfaces.http.model_provider_diagnostics import _classify_probe_error
from app.models.usage import AuditLog
from tests import test_model_provider_diagnostics_f221 as base

diag_client = base.diag_client
admin_ctx = base.admin_ctx
BASE = base.BASE
FACTORY = "app.interfaces.http.model_provider_diagnostics.default_provider_factory"


class ConnectError(Exception):
    pass


class NetworkDown(Exception):
    pass


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (UnknownProviderError("secret-name"), "unknown_provider"),
        (ProviderUnavailableError("key=sk-live"), "configuration_error"),
        (ProviderTimeoutError("slow"), "timeout"),
        (TimeoutError(), "timeout"),
        (ConnectError("https://internal:9999/v1"), "unreachable"),
        (NetworkDown("x"), "unreachable"),
        (ValueError("token=abc"), "error"),
    ],
)
def test_classify_probe_error_never_leaks_exception_text(exc: Exception, code: str) -> None:
    got_code, message = _classify_probe_error(exc)
    assert got_code == code
    for secret in ("secret-name", "sk-live", "internal:9999", "token=abc"):
        assert secret not in message


@pytest.mark.asyncio
async def test_local_chat_and_embedding_cards(diag_client, admin_ctx, monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "local_llm_model", "llama-local")
    monkeypatch.setattr(settings, "local_llm_base_url", "http://llm.internal:11434/v1")
    monkeypatch.setattr(settings, "embedding_default_provider", "local")
    monkeypatch.setattr(settings, "local_embedding_model", "bge-local")
    monkeypatch.setattr(settings, "local_embedding_base_url", "http://emb.internal:8080")

    r = await diag_client.get(BASE, headers=base._auth(admin_ctx["token"]))
    assert r.status_code == 200
    cards = {c["provider_key"]: c for c in r.json()["providers"]}
    assert cards["chat"]["provider_type"] == "local"
    assert cards["chat"]["model_name"] == "llama-local"
    assert cards["chat"]["is_configured"] is True
    assert cards["embeddings"]["provider_type"] == "local"
    assert cards["embeddings"]["model_name"] == "bge-local"
    assert cards["embeddings"]["is_configured"] is True
    # base URLs are never exposed
    assert "internal" not in r.text

    monkeypatch.setattr(settings, "local_llm_model", "   ")
    monkeypatch.setattr(settings, "local_embedding_base_url", None)
    r = await diag_client.get(BASE, headers=base._auth(admin_ctx["token"]))
    cards = {c["provider_key"]: c for c in r.json()["providers"]}
    assert cards["chat"]["is_configured"] is False
    assert cards["embeddings"]["is_configured"] is False


@pytest.mark.asyncio
async def test_embeddings_probe_failures_are_coded_and_audited(
    diag_client, admin_ctx, db_session, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "embedding_default_provider", "local")
    monkeypatch.setattr(settings, "local_embedding_model", "bge-local")
    headers = base._auth(admin_ctx["token"])

    cases = [
        (ProviderTimeoutError("slow"), "timeout"),
        (ConnectError("http://emb.internal"), "unreachable"),
        (ProviderUnavailableError("missing key"), "configuration_error"),
    ]
    for exc, code in cases:
        provider = MagicMock()
        provider.embed = AsyncMock(side_effect=exc)
        with patch(f"{FACTORY}.get_embedding_provider", return_value=provider):
            r = await diag_client.post(
                f"{BASE}/test", json={"provider_key": "embeddings"}, headers=headers
            )
        assert r.status_code == 200
        body = r.json()
        assert body["status"] == code
        assert body["error_code"] == code
        assert body["provider_key"] == "embeddings"
        assert body["provider_type"] == "local"
        assert body["model_name"] == "bge-local"
        assert "internal" not in r.text and "missing key" not in r.text

    entries = (
        (
            await db_session.execute(
                select(AuditLog).where(AuditLog.organization_id == UUID(admin_ctx["org_id"]))
            )
        )
        .scalars()
        .all()
    )
    assert len(entries) == 3
    assert {e.metadata_json["error_code"] for e in entries} == {
        "timeout",
        "unreachable",
        "configuration_error",
    }
    assert all(e.metadata_json["provider_key"] == "embeddings" for e in entries)


@pytest.mark.asyncio
async def test_chat_probe_with_local_provider_and_unknown_provider(
    diag_client, admin_ctx, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "local")
    monkeypatch.setattr(settings, "local_llm_model", "llama-local")
    headers = base._auth(admin_ctx["token"])

    provider = MagicMock()
    provider.complete = AsyncMock(side_effect=UnknownProviderError("nope"))
    with patch(f"{FACTORY}.get_chat_provider", return_value=provider):
        r = await diag_client.post(f"{BASE}/test", json={"provider_key": "chat"}, headers=headers)
    body = r.json()
    assert body["status"] == "unknown_provider"
    assert body["provider_type"] == "local"
    assert body["model_name"] == "llama-local"
    assert "nope" not in r.text


@pytest.mark.asyncio
async def test_unrecognised_provider_types_render_unconfigured_cards(
    diag_client, admin_ctx, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "llm_default_provider", "mystery")
    monkeypatch.setattr(settings, "embedding_default_provider", "mystery")
    r = await diag_client.get(BASE, headers=base._auth(admin_ctx["token"]))
    assert r.status_code == 200
    for card in r.json()["providers"]:
        assert card["provider_type"] == "mystery"
        assert card["model_name"] == ""
        assert card["is_configured"] is False
        assert card["capability"] is None


@pytest.mark.asyncio
async def test_embeddings_probe_uses_openai_model_name(diag_client, admin_ctx, monkeypatch) -> None:
    monkeypatch.setattr(settings, "embedding_default_provider", "openai")
    monkeypatch.setattr(settings, "openai_embedding_model", "text-embedding-test")
    provider = MagicMock()
    provider.embed = AsyncMock(return_value=MagicMock())
    with patch(f"{FACTORY}.get_embedding_provider", return_value=provider):
        r = await diag_client.post(
            f"{BASE}/test",
            json={"provider_key": "embeddings"},
            headers=base._auth(admin_ctx["token"]),
        )
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["model_name"] == "text-embedding-test"
    sent = provider.embed.await_args.args[0]
    assert sent.texts == ["test"]
    assert sent.model == "text-embedding-test"


@pytest.mark.asyncio
async def test_gemini_embedding_card_and_probe_use_the_gemini_model(
    diag_client, admin_ctx, monkeypatch
) -> None:
    monkeypatch.setattr(settings, "embedding_default_provider", "gemini")
    monkeypatch.setattr(settings, "gemini_embedding_model", "gemini-embedding-001")
    monkeypatch.setattr(settings, "gemini_api_key", None)
    r = await diag_client.get(BASE, headers=base._auth(admin_ctx["token"]))
    card = {c["provider_key"]: c for c in r.json()["providers"]}["embeddings"]
    assert card["provider_type"] == "gemini"
    assert card["model_name"] == "gemini-embedding-001"
    assert card["is_configured"] is False

    provider = MagicMock()
    provider.embed = AsyncMock(return_value=MagicMock())
    with patch(f"{FACTORY}.get_embedding_provider", return_value=provider):
        r = await diag_client.post(
            f"{BASE}/test",
            json={"provider_key": "embeddings"},
            headers=base._auth(admin_ctx["token"]),
        )
    assert r.json()["model_name"] == "gemini-embedding-001"
    assert provider.embed.await_args.args[0].model == "gemini-embedding-001"
