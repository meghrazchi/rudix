from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.token_codec import create_app_access_token
from app.clients import object_storage
from app.interfaces.http import documents as documents_http
from app.models.collection import Collection, CollectionDocument
from app.models.connector_source import SourceReference
from app.models.enums import DocumentStatus
from tests.test_citation_preview_api_f319 import (
    _auth_headers as citation_headers,
)
from tests.test_citation_preview_api_f319 import (
    _seed_connector_citation,
    citation_client,
)
from tests.test_citation_preview_api_f319 import (
    _seed_org_user as seed_citation_org,
)
from tests.test_documents_read_api import (
    _auth_headers,
    _seed_document,
    _seed_principal,
    documents_client,
)

__all__ = ["citation_client", "documents_client"]


def _token(user: Any, org: Any) -> str:
    return create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )


class _ChunkedStored:
    """A stored object that streams in several chunks and fails to close."""

    def __init__(self) -> None:
        self.response = {"ContentLength": 9}
        self.closed = False

    async def iter_chunks(self, chunk_size: int = 0) -> Any:
        for chunk in (b"abc", b"def", b"ghi"):
            yield chunk

    async def close(self) -> None:
        self.closed = True
        raise RuntimeError("close failed")


@pytest.mark.asyncio
async def test_download_streams_every_chunk_and_ignores_close_failures(
    documents_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, org, _ = await _seed_principal(db_session)
    document = await _seed_document(
        db_session,
        organization=org,
        uploader=user,
        filename="chunked.pdf",
        status=DocumentStatus.indexed,
    )
    stored = _ChunkedStored()

    async def get_object(*_a: Any, **_k: Any) -> _ChunkedStored:
        return stored

    monkeypatch.setattr(
        documents_http.storage_client_module, "get_object_storage_client", lambda: object()
    )
    monkeypatch.setattr(object_storage, "get_object", get_object)
    response = await documents_client.get(
        f"/api/v1/documents/{document.id}/download",
        headers=_auth_headers(token=_token(user, org), organization_id=str(org.id)),
    )
    assert response.status_code == 200
    assert response.content == b"abcdefghi"
    assert stored.closed is True


@pytest.mark.asyncio
async def test_download_without_object_storage_is_503(
    documents_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, org, _ = await _seed_principal(db_session)
    document = await _seed_document(
        db_session,
        organization=org,
        uploader=user,
        filename="nostorage.pdf",
        status=DocumentStatus.indexed,
    )
    monkeypatch.setattr(
        documents_http.storage_client_module, "get_object_storage_client", lambda: None
    )
    response = await documents_client.get(
        f"/api/v1/documents/{document.id}/download",
        headers=_auth_headers(token=_token(user, org), organization_id=str(org.id)),
    )
    assert response.status_code == 503
    assert response.json()["detail"] == "Object storage is unavailable"


@pytest.mark.asyncio
async def test_list_includes_collection_memberships(
    documents_client: AsyncClient, db_session: AsyncSession
) -> None:
    user, org, _ = await _seed_principal(db_session)
    document = await _seed_document(
        db_session,
        organization=org,
        uploader=user,
        filename="in-collection.pdf",
        status=DocumentStatus.indexed,
    )
    collection = Collection(organization_id=org.id, owner_id=user.id, name="Handbook")
    db_session.add(collection)
    await db_session.flush()
    db_session.add(CollectionDocument(collection_id=collection.id, document_id=document.id))
    await db_session.commit()

    response = await documents_client.get(
        "/api/v1/documents",
        headers=_auth_headers(token=_token(user, org), organization_id=str(org.id)),
    )
    assert response.status_code == 200, response.text
    (item,) = [i for i in response.json()["items"] if i["document_id"] == str(document.id)]
    assert [c["name"] for c in item["collections"]] == ["Handbook"]
    assert item["collections"][0]["collection_id"] == str(collection.id)


@pytest.mark.asyncio
async def test_detail_of_a_connector_document_carries_its_source(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await seed_citation_org(db_session)
    document, _chunk, _citation = await _seed_connector_citation(
        db_session, organization=org, uploader=user
    )
    chunk_reference = (await db_session.execute(select(SourceReference))).scalar_one()
    db_session.add(
        SourceReference(
            organization_id=org.id,
            source_document_id=chunk_reference.source_document_id,
            external_item_id=chunk_reference.external_item_id,
            document_id=document.id,
            chunk_id=None,
            reference_type="connector_document",
            source_url=chunk_reference.source_url,
            title=chunk_reference.title,
            locator_json=dict(chunk_reference.locator_json),
            metadata_json=dict(chunk_reference.metadata_json),
        )
    )
    await db_session.commit()
    response = await citation_client.get(
        f"/api/v1/documents/{document.id}",
        headers=citation_headers(
            token=_token(user, org), organization_id=str(org.id), request_id="req-detail"
        ),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["source_provider"] == "confluence"
    assert body["source_title"] == "Connector Source Title"
    assert body["source_key"] == "page-123"
    assert body["source_sync_version"] == 5
    assert body["source_visibility"] == "org_wide"
    assert body["source_trust_status"] == "trusted"
    assert body["source_link_allowed"] is True


@pytest.mark.asyncio
async def test_detail_reraises_unrelated_database_errors_from_the_timeline(
    documents_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    user, org, _ = await _seed_principal(db_session)
    document = await _seed_document(
        db_session,
        organization=org,
        uploader=user,
        filename="timeline.pdf",
        status=DocumentStatus.indexed,
    )

    async def broken(*_a: Any, **_k: Any) -> Any:
        raise ProgrammingError("SELECT 1", {}, Exception("syntax error at or near FROM"))

    monkeypatch.setattr(documents_http.pipeline_repository, "resolve_latest_pipeline_run", broken)
    with pytest.raises(ProgrammingError):
        await documents_client.get(
            f"/api/v1/documents/{document.id}",
            headers=_auth_headers(token=_token(user, org), organization_id=str(org.id)),
        )
