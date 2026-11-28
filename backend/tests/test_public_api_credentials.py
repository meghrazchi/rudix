"""Credentials that act for no user on the public write routes (R09-07 review fix).

The upload, delete, and chat routes record the acting user in columns that reference
``users``. A service-account principal carries the account id and an API key without a
creator carries its own id, so on PostgreSQL those requests failed with ``500``
(foreign-key violation). They now answer ``403 CREDENTIAL_NOT_LINKED_TO_USER``; document
reads keep working. ``both_dialects``: the PostgreSQL run enforces the foreign keys.
"""

from __future__ import annotations

from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _auth_headers,
    _seed_principal,
    chat_query_client,  # noqa: F401  (fixture)
)
from test_documents_upload_api import FakeProcessDocumentTask
from test_public_api_quickstart import PDF_BYTES, ingestion_fakes  # noqa: F401  (fixture)

from app.auth.credential_scopes import (
    CREDENTIAL_NOT_LINKED_TO_USER_DETAIL,
    credential_acts_for_user,
)
from app.auth.models import AuthenticatedPrincipal
from app.auth.token_codec import create_app_access_token
from app.models.api_key import ApiKey
from app.models.chat import ChatSession
from app.models.document import Document
from app.models.enums import OrganizationRole

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

CODE = "CREDENTIAL_NOT_LINKED_TO_USER"
SCOPES = ["documents:write", "chat:write"]


async def _owner_headers(db_session: AsyncSession) -> tuple[dict[str, str], UUID]:
    owner, organization, _ = await _seed_principal(db_session, role=OrganizationRole.owner)
    await db_session.commit()
    token = create_app_access_token(
        subject=owner.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    return _auth_headers(token=token, organization_id=str(organization.id)), organization.id


async def _upload(client: AsyncClient, headers: dict[str, str]) -> str:
    response = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["document_id"])


async def _service_account_headers(client: AsyncClient, owner: dict[str, str]) -> dict[str, str]:
    account = await client.post(
        "/api/v1/admin/service-accounts", headers=owner, json={"name": "ci", "scopes": SCOPES}
    )
    assert account.status_code == 201, account.text
    token = await client.post(
        f"/api/v1/admin/service-accounts/{account.json()['id']}/tokens",
        headers=owner,
        json={"name": "ci-token"},
    )
    assert token.status_code == 201, token.text
    return {"Authorization": f"Bearer {token.json()['raw_token']}"}


def _assert_not_linked(response: object) -> None:
    status_code = getattr(response, "status_code", None)
    assert status_code == 403, getattr(response, "text", "")
    error = response.json()["error"]  # type: ignore[attr-defined]
    assert error["code"] == CODE
    assert error["message"] == CREDENTIAL_NOT_LINKED_TO_USER_DETAIL


async def _count(db_session: AsyncSession, model: type, organization_id: UUID) -> int:
    stmt = select(func.count()).select_from(model).where(model.organization_id == organization_id)
    return int((await db_session.execute(stmt)).scalar_one())


async def test_service_account_reads_but_cannot_write(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,  # noqa: F811
) -> None:
    owner, organization_id = await _owner_headers(db_session)
    document_id = await _upload(chat_query_client, owner)
    svc = await _service_account_headers(chat_query_client, owner)

    for path in (
        "/api/v1/documents",
        f"/api/v1/documents/{document_id}",
        f"/api/v1/documents/{document_id}/status",
    ):
        read = await chat_query_client.get(path, headers=svc)
        assert read.status_code == 200, (path, read.text)

    calls_before = len(ingestion_fakes.delay_calls)
    _assert_not_linked(
        await chat_query_client.post(
            "/api/v1/documents/upload",
            headers=svc,
            files={"file": ("other.pdf", PDF_BYTES, "application/pdf")},
        )
    )
    _assert_not_linked(
        await chat_query_client.post("/api/v1/chat", headers=svc, json={"question": "Leave?"})
    )
    _assert_not_linked(await chat_query_client.post("/api/v1/chat/sessions", headers=svc, json={}))
    _assert_not_linked(await chat_query_client.get("/api/v1/chat/sessions", headers=svc))
    _assert_not_linked(
        await chat_query_client.delete(f"/api/v1/documents/{document_id}", headers=svc)
    )

    assert len(ingestion_fakes.delay_calls) == calls_before
    assert await _count(db_session, Document, organization_id) == 1
    assert await _count(db_session, ChatSession, organization_id) == 0
    document = await db_session.get(Document, UUID(document_id))
    assert document is not None
    await db_session.refresh(document)
    assert document.status != "delete_requested"


async def test_api_key_whose_creator_is_gone_is_refused(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,  # noqa: F811
) -> None:
    owner, organization_id = await _owner_headers(db_session)
    created = await chat_query_client.post(
        "/api/v1/admin/api-keys", headers=owner, json={"name": "orphan", "scopes": SCOPES}
    )
    assert created.status_code == 201, created.text
    key = {"Authorization": f"Bearer {created.json()['raw_key']}"}
    await db_session.execute(
        update(ApiKey).where(ApiKey.id == UUID(created.json()["id"])).values(created_by_id=None)
    )
    await db_session.commit()

    _assert_not_linked(
        await chat_query_client.post(
            "/api/v1/documents/upload",
            headers=key,
            files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
        )
    )
    _assert_not_linked(
        await chat_query_client.post("/api/v1/chat", headers=key, json={"question": "Leave?"})
    )
    assert await _count(db_session, Document, organization_id) == 0
    assert ingestion_fakes.delay_calls == []


def _principal(**overrides: object) -> AuthenticatedPrincipal:
    values: dict[str, object] = {
        "user_id": "u-1",
        "organization_id": "o-1",
        "auth_provider": "app",
    }
    values.update(overrides)
    return AuthenticatedPrincipal(**values)  # type: ignore[arg-type]


def test_credential_acts_for_user() -> None:
    assert credential_acts_for_user(_principal())
    perms = frozenset({"documents.upload"})
    key = {"auth_provider": "api_key", "api_key_permissions": perms}
    assert credential_acts_for_user(_principal(api_key_id="k-1", **key))
    assert not credential_acts_for_user(_principal(user_id="k-1", api_key_id="k-1", **key))
    assert credential_acts_for_user(_principal(**key))
    svc = {"auth_provider": "service_account", "api_key_permissions": perms}
    assert not credential_acts_for_user(_principal(user_id="acct-1", api_key_id="t-1", **svc))
