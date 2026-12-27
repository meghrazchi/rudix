from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.token_codec import create_app_access_token
from app.interfaces.http import documents as documents_http
from app.models.citation import Citation
from app.models.connector_source import SourceReference
from app.models.document import DocumentChunk
from app.models.document_version import DocumentVersion
from tests.test_citation_preview_api_f319 import (
    _auth_headers,
    _seed_connector_citation,
    _seed_org_user,
    _seed_uploaded_citation,
    citation_client,
)

__all__ = ["citation_client"]


async def _preview(client: AsyncClient, org: Any, user: Any, document: Any, citation: Any) -> Any:
    token = create_app_access_token(
        subject=user.external_auth_id, organization_id=str(org.id), expires_in_seconds=600
    )
    return await client.get(
        f"/api/v1/documents/{document.id}/citations/{citation.id}/preview",
        headers=_auth_headers(token=token, organization_id=str(org.id), request_id="req-cov2"),
    )


@pytest.mark.asyncio
async def test_preview_is_not_indexed_when_the_cited_chunk_is_gone(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _seed_org_user(db_session)
    document, chunk, _msg, citation = await _seed_uploaded_citation(
        db_session, organization=org, uploader=user
    )
    await db_session.execute(delete(DocumentChunk).where(DocumentChunk.id == chunk.id))
    await db_session.commit()

    response = await _preview(citation_client, org, user, document, citation)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "citation_not_indexed"
    assert response.json()["detail"]["request_id"] == "req-cov2"


@pytest.mark.asyncio
async def test_connector_preview_requires_source_provenance(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _seed_org_user(db_session)
    document, _chunk, citation = await _seed_connector_citation(
        db_session, organization=org, uploader=user
    )
    await db_session.execute(delete(SourceReference))
    await db_session.commit()

    response = await _preview(citation_client, org, user, document, citation)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "citation_not_indexed"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("trust_status", "expected_status", "expected_code"),
    [
        ("revoked", 404, "citation_unauthorized"),
        ("deleted", 410, "citation_deleted"),
        ("stale", 409, "citation_stale"),
    ],
)
async def test_connector_preview_refuses_untrusted_sources(
    citation_client: AsyncClient,
    db_session: AsyncSession,
    trust_status: str,
    expected_status: int,
    expected_code: str,
) -> None:
    org, user = await _seed_org_user(db_session)
    document, _chunk, citation = await _seed_connector_citation(
        db_session, organization=org, uploader=user
    )
    reference = (await db_session.execute(select(SourceReference))).scalar_one()
    reference.metadata_json = {**reference.metadata_json, "trust_status": trust_status}
    await db_session.commit()

    response = await _preview(citation_client, org, user, document, citation)
    assert response.status_code == expected_status
    assert response.json()["detail"]["code"] == expected_code


@pytest.mark.asyncio
async def test_preview_reports_index_time_and_no_made_up_highlight(
    citation_client: AsyncClient, db_session: AsyncSession
) -> None:
    org, user = await _seed_org_user(db_session)
    document, _chunk, _message, citation = await _seed_uploaded_citation(
        db_session, organization=org, uploader=user
    )
    indexed_at = datetime(2031, 3, 4, 5, 6, 7, tzinfo=UTC)
    version = DocumentVersion(
        document_id=document.id,
        organization_id=org.id,
        version_number=1,
        change_reason="initial_upload",
        filename=document.filename,
        status="indexed",
        indexed_at=indexed_at,
    )
    db_session.add(version)
    await db_session.flush()
    document.current_version_id = version.id
    stored = await db_session.get(Citation, citation.id)
    assert stored is not None
    stored.start_offset = None
    stored.end_offset = None
    await db_session.commit()

    response = await _preview(citation_client, org, user, document, citation)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["document_last_indexed_at"].startswith("2031-03-04T05:06:07")
    # Without stored offsets the place of the quote is not known, so nothing is marked.
    assert body["highlight_start_offset"] is None
    assert body["highlight_end_offset"] is None


@pytest.mark.asyncio
async def test_connector_source_link_permission_rules(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = uuid4(), uuid4()
    allowed = documents_http._connector_source_link_allowed
    assert (
        await allowed(
            db_session,
            organization_id=org,
            user_id=user,
            connection_id=None,
            source_visibility="org_wide",
        )
        is False
    )
    assert (
        await allowed(
            db_session,
            organization_id=org,
            user_id=user,
            connection_id=uuid4(),
            source_visibility="org_wide",
        )
        is True
    )

    seen: list[dict[str, Any]] = []

    async def acl(_db: Any, **kwargs: Any) -> bool:
        seen.append(kwargs)
        return kwargs["user_id"] == user

    monkeypatch.setattr(documents_http.document_lookup_repository, "has_user_source_acl_allow", acl)
    connection = uuid4()
    restricted = await allowed(
        db_session,
        organization_id=org,
        user_id=user,
        connection_id=connection,
        source_visibility="restricted",
    )
    assert restricted is True
    assert seen == [{"organization_id": org, "user_id": user, "connection_id": connection}]
    other = await allowed(
        db_session,
        organization_id=org,
        user_id=uuid4(),
        connection_id=connection,
        source_visibility=None,
    )
    assert other is False


def test_timeline_status_mapping_covers_every_node_status() -> None:
    mapped = {
        status: documents_http._timeline_status_from_event(status)
        for status in ("started", "completed", "failed", "skipped", "queued", "unknown")
    }
    assert mapped["started"] == "running"
    assert mapped["queued"] == "pending"
    assert mapped["failed"] == "failed"
    assert mapped["skipped"] == "skipped"
    assert mapped["completed"] == "completed"
    assert mapped["unknown"] == "pending"
