"""Bot channel-scope, delivery token, and OAuth conflict branches (coverage round 2)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.bots.repositories.bots import BotInstallationScopeConflictError, BotRepository
from app.domains.bots.services import channel_scopes
from app.domains.bots.services import oauth as oauth_module
from app.domains.bots.services.credential_vault import BotCredentialError, BotCredentialVault
from app.domains.bots.services.delivery import BotDeliveryService
from app.domains.bots.services.oauth import BotOAuthError, BotSlackOAuthService
from app.domains.chat.schemas.chat import ChatQueryRequest
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.models.organization import Organization
from app.models.user import User


def test_document_cap_is_read_from_the_chat_schema_with_a_safe_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert channel_scopes._chat_document_cap() == channel_scopes.MAX_REQUESTED_DOCUMENT_IDS
    field = SimpleNamespace(metadata=[object(), SimpleNamespace(max_length="n/a")])
    monkeypatch.setitem(ChatQueryRequest.model_fields, "document_ids", field)  # type: ignore[arg-type]
    assert channel_scopes._chat_document_cap() == 50


@pytest.mark.asyncio
async def test_documents_in_collections_short_circuits_and_rejects_bad_ids(
    db_session: AsyncSession,
) -> None:
    org = uuid4()
    assert (
        await channel_scopes._documents_in_collections(
            db_session, organization_id=org, document_ids=set(), collection_ids={str(uuid4())}
        )
        == set()
    )
    assert (
        await channel_scopes._documents_in_collections(
            db_session, organization_id=org, document_ids={str(uuid4())}, collection_ids=set()
        )
        == set()
    )
    with pytest.raises(channel_scopes.BotScopeRejectedError):
        await channel_scopes._documents_in_collections(
            db_session, organization_id=org, document_ids={"nope"}, collection_ids={str(uuid4())}
        )


def test_delivery_token_loading_degrades_to_none() -> None:
    class Vault:
        def __init__(self, payload: Any = None, error: Exception | None = None) -> None:
            self.payload = payload
            self.error = error

        def load_bot_token(self, installation: Any) -> Any:
            if self.error is not None:
                raise self.error
            return self.payload

    def token(vault: Vault) -> str | None:
        service = BotDeliveryService(credential_vault=vault)  # type: ignore[arg-type]
        return service._load_token(SimpleNamespace())  # type: ignore[arg-type]

    assert token(Vault(error=BotCredentialError("bad"))) is None
    assert token(Vault(payload=None)) is None
    assert token(Vault(payload=SimpleNamespace(bot_token="   "))) is None
    assert token(Vault(payload=SimpleNamespace(bot_token=" xoxb-1 "))) == "xoxb-1"


@pytest.mark.asyncio
async def test_oauth_install_reports_a_tenant_scope_conflict(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "bot_slack_client_id", "cid")
    monkeypatch.setattr(settings, "bot_slack_client_secret", SecretStr("csecret"))
    monkeypatch.setattr(settings, "bot_slack_oauth_scopes", "chat:write")
    monkeypatch.setattr(settings, "bot_slack_oauth_redirect_uri", None)
    org = Organization(name="Bot", slug=f"bot-{uuid4().hex}")
    db_session.add(org)
    await db_session.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4().hex}", email=f"{uuid4().hex}@e.com"
    )
    db_session.add(user)
    await db_session.flush()

    class ConflictingRepository(BotRepository):
        async def create_installation(self, *args: Any, **kwargs: Any) -> Any:
            raise BotInstallationScopeConflictError()

    service = BotSlackOAuthService(
        credential_vault=BotCredentialVault(cipher=CredentialCipher(secret="s", key_id="k")),
        repository=ConflictingRepository(),
        timeout_seconds=2,
    )
    real_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "ok": True,
                "access_token": "xoxb-secret-token",
                "bot_user_id": "UBOT",
                "app_id": "A1",
                "scope": "chat:write",
                "team": {"id": "T9", "name": "Acme"},
            },
        )

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(oauth_module.httpx, "AsyncClient", factory)
    state = (await service.begin_install(db_session, organization_id=org.id, user_id=user.id)).state
    with pytest.raises(BotOAuthError, match="already connected to another organization"):
        await service.complete_install(db_session, state=state, code="code")
