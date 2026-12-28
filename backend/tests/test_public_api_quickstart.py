"""The docs/29 quickstart runs through the app with the existing fakes (R09-07).

Steps as documented: an owner creates an API key (the UI calls ``POST /admin/api-keys``),
then the integrator uses only that key: upload a file, poll its status, ask a question, read
the citations, and list chat sessions. Indexing itself is the worker's job; the test marks the
uploaded document indexed and points the fake vector store at its chunk, as the worker would.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import pytest
from chat_golden_providers import RecordingChatProvider, install_providers
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    FakeQdrantClient,
    FakeQdrantResult,
    _auth_headers,
    _seed_principal,
    chat_query_client,  # noqa: F401  (pytest fixture re-export)
)
from test_documents_upload_api import (
    FakeMalwareScanService,
    FakeObjectStorage,
    FakeProcessDocumentTask,
)

from app.auth.token_codec import create_app_access_token
from app.clients import object_storage_client as storage_client_module
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.prompt_templates.services.prompt_template_service import PromptTemplateService
from app.interfaces.http import documents as documents_api
from app.models.document import Document, DocumentChunk
from app.models.enums import OrganizationRole

# both_dialects: the PostgreSQL run enforces the users foreign keys the key's writes rely on.
pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

QUESTION = "How much annual leave is provided?"
TEXT = "Employees receive twenty days of annual leave."
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


@pytest.fixture
def ingestion_fakes(monkeypatch: pytest.MonkeyPatch) -> FakeProcessDocumentTask:
    monkeypatch.setattr(storage_client_module, "object_storage_client", FakeObjectStorage())
    monkeypatch.setattr(documents_api, "malware_scan_service", FakeMalwareScanService())
    task = FakeProcessDocumentTask()
    monkeypatch.setattr(documents_api, "process_document", task)
    monkeypatch.setattr(settings, "max_upload_size_mb", 25)
    return task


async def _create_key(client: AsyncClient, owner_headers: dict[str, str], scopes: list[str]) -> str:
    response = await client.post(
        "/api/v1/admin/api-keys",
        headers=owner_headers,
        json={"name": f"quickstart-{uuid4().hex[:6]}", "scopes": scopes},
    )
    assert response.status_code == 201, response.text
    raw_key = response.json()["raw_key"]
    assert raw_key.startswith("rudix_")
    return str(raw_key)


async def _index_like_the_worker(db_session: AsyncSession, document_id: str, org_id: UUID) -> None:
    document = await db_session.get(Document, UUID(document_id))
    assert document is not None
    chunk = DocumentChunk(
        document_id=document.id,
        page_number=1,
        chunk_index=0,
        text=TEXT,
        token_count=12,
        embedding_model=settings.openai_embedding_model,
        index_version=settings.document_index_version,
        qdrant_point_id=f"{document.id}:{settings.document_index_version}:0",
    )
    db_session.add(chunk)
    document.status = "indexed"
    await db_session.commit()
    payload: dict[str, Any] = {
        "organization_id": str(org_id),
        "document_id": str(document.id),
        "chunk_id": str(chunk.id),
        "filename": document.filename,
        "page_number": 1,
        "text": TEXT,
    }
    qdrant_module.qdrant_client = FakeQdrantClient([FakeQdrantResult(score=0.92, payload=payload)])


async def test_quickstart_flow_with_an_api_key(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    ingestion_fakes: FakeProcessDocumentTask,
) -> None:
    provider = RecordingChatProvider()
    install_providers(monkeypatch, provider)
    owner, organization, _ = await _seed_principal(db_session, role=OrganizationRole.owner)
    await PromptTemplateService().ensure_default_templates(
        db_session, organization_id=organization.id
    )
    await db_session.commit()
    owner_token = create_app_access_token(
        subject=owner.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    owner_headers = _auth_headers(token=owner_token, organization_id=str(organization.id))

    # 1. Create a key (Admin -> API keys in the UI).
    raw_key = await _create_key(chat_query_client, owner_headers, ["documents:write", "chat:write"])
    key_headers = {"Authorization": f"Bearer {raw_key}"}

    # 2. Upload.
    upload = await chat_query_client.post(
        "/api/v1/documents/upload",
        headers=key_headers,
        files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    document_id = upload.json()["document_id"]
    assert upload.json()["status"] == "uploaded"
    assert len(ingestion_fakes.delay_calls) == 1

    # 3. Poll the status until the worker has indexed it.
    status_before = await chat_query_client.get(
        f"/api/v1/documents/{document_id}/status", headers=key_headers
    )
    assert status_before.status_code == 200, status_before.text
    assert status_before.json()["status"] != "indexed"
    await _index_like_the_worker(db_session, document_id, organization.id)
    status_after = await chat_query_client.get(
        f"/api/v1/documents/{document_id}/status", headers=key_headers
    )
    assert status_after.json()["status"] == "indexed"

    # 4. Ask, and read the citations.
    answer = await chat_query_client.post(
        "/api/v1/chat",
        headers=key_headers,
        json={"question": QUESTION, "top_k": 3, "rerank": False},
    )
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["not_found"] is False
    assert body["citations"], body
    assert {c["document_id"] for c in body["citations"]} == {document_id}

    # 5. The conversation is listed for the key's owner.
    sessions = await chat_query_client.get("/api/v1/chat/sessions", headers=key_headers)
    assert sessions.status_code == 200, sessions.text
    assert body["chat_session_id"] in {s["session_id"] for s in sessions.json()["items"]}
    messages = await chat_query_client.get(
        f"/api/v1/chat/sessions/{body['chat_session_id']}/messages", headers=key_headers
    )
    assert messages.status_code == 200, messages.text

    # 6. The documents list is readable with the same key.
    listing = await chat_query_client.get("/api/v1/documents", headers=key_headers)
    assert listing.status_code == 200
    assert document_id in {item["document_id"] for item in listing.json()["items"]}


async def test_key_without_the_scope_is_refused(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,
) -> None:
    owner, organization, _ = await _seed_principal(db_session, role=OrganizationRole.owner)
    owner_token = create_app_access_token(
        subject=owner.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    owner_headers = _auth_headers(token=owner_token, organization_id=str(organization.id))
    raw_key = await _create_key(chat_query_client, owner_headers, ["documents:read"])
    key_headers = {"Authorization": f"Bearer {raw_key}"}

    upload = await chat_query_client.post(
        "/api/v1/documents/upload",
        headers=key_headers,
        files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
    )
    assert upload.status_code == 403
    assert upload.json()["error"]["message"] == "API key does not have the required scopes"
    chat = await chat_query_client.post(
        "/api/v1/chat", headers=key_headers, json={"question": QUESTION}
    )
    assert chat.status_code == 403
    sessions = await chat_query_client.get("/api/v1/chat/sessions", headers=key_headers)
    assert sessions.status_code == 403
    assert ingestion_fakes.delay_calls == []


async def test_viewer_user_still_cannot_upload(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,
) -> None:
    viewer, organization, _ = await _seed_principal(db_session, role=OrganizationRole.viewer)
    token = create_app_access_token(
        subject=viewer.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    upload = await chat_query_client.post(
        "/api/v1/documents/upload",
        headers=_auth_headers(token=token, organization_id=str(organization.id)),
        files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
    )
    assert upload.status_code == 403
    assert upload.json()["error"]["message"] == "Insufficient role for requested operation"
