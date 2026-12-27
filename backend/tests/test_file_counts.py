"""Lists and totals show the files a person can see, and never deleted ones."""

from __future__ import annotations

from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.documents import listable_documents
from app.auth.token_codec import create_app_access_token
from app.domains.collections.repositories.collections import CollectionRepository
from app.interfaces.http import documents as documents_http
from app.models.authorization import ResourceAccessDeny
from app.models.enums import DocumentStatus, OrganizationRole
from tests.test_documents_read_api import (
    _auth_headers,
    _seed_document,
    _seed_principal,
    _seed_user_for_org,
    documents_client,
)

__all__ = ["documents_client"]
pytestmark = pytest.mark.asyncio


class World:
    """Six files: four indexed, one failed, one deleted; two of them denied to the member."""

    def __init__(self, client: AsyncClient, member: Any, admin: Any, org: Any) -> None:
        self.client, self.member, self.admin, self.org = client, member, admin, org
        self.collection_id = ""
        self.empty_id = ""

    async def get(self, user: Any, path: str, **params: Any) -> dict[str, Any]:
        token = create_app_access_token(
            subject=user.external_auth_id, organization_id=str(self.org.id), expires_in_seconds=600
        )
        response = await self.client.get(
            f"/api/v1/{path}",
            headers=_auth_headers(token=token, organization_id=str(self.org.id)),
            params=params,
        )
        assert response.status_code == 200, response.text
        return response.json()


@pytest.fixture
async def world(documents_client: AsyncClient, db_session: AsyncSession) -> World:
    member, org, _ = await _seed_principal(db_session)
    admin = await _seed_user_for_org(db_session, organization=org, role=OrganizationRole.admin)
    repo = CollectionRepository()
    collections = [
        await repo.create(
            db_session,
            organization_id=org.id,
            owner_id=admin.id,
            name=name,
            description=None,
            access_policy="org_wide",
        )
        for name in ("Files", "Empty")
    ]
    names = ["a", "b", "c", "d"]
    statuses = [DocumentStatus.indexed] * 4 + [DocumentStatus.failed, DocumentStatus.deleted]
    for name, status in zip([*names, "failed", "gone"], statuses, strict=True):
        document = await _seed_document(
            db_session, organization=org, uploader=admin, filename=f"{name}.pdf", status=status
        )
        await repo.add_document(
            db_session, collection_id=collections[0].id, document_id=document.id
        )
        if name in ("a", "c"):
            db_session.add(
                ResourceAccessDeny(
                    organization_id=org.id,
                    resource_type="document",
                    resource_id=str(document.id),
                    principal_type="user",
                    principal_value=str(member.id),
                    user_id=member.id,
                    action="read_only",
                    status="active",
                )
            )
    await db_session.commit()
    world = World(documents_client, member, admin, org)
    world.collection_id, world.empty_id = (str(c.id) for c in collections)
    return world


def names(body: dict[str, Any]) -> list[str]:
    return [item["filename"] for item in body["items"]]


async def test_document_list_pages_and_total_match(world: World) -> None:
    query = {"sort_by": "filename", "sort_order": "asc", "limit": 2}
    everything = await world.get(world.admin, "documents", **query)
    assert (names(everything), everything["total"]) == (["a.pdf", "b.pdf"], 5)

    first = await world.get(world.member, "documents", **query)
    second = await world.get(world.member, "documents", **query, offset=2)
    assert (names(first), names(second)) == (["b.pdf", "d.pdf"], ["failed.pdf"])
    assert first["total"] == second["total"] == 3
    # Deleted files are listed only when asked for.
    assert (await world.get(world.admin, "documents", status="deleted"))["total"] == 1


async def test_without_a_total_each_page_is_checked(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = await world.get(world.member, "documents", include_total=False)
    assert (sorted(names(page)), page["total"]) == (["b.pdf", "d.pdf", "failed.pdf"], None)
    # Too many files to check them all: no total is better than a wrong one.
    monkeypatch.setattr(documents_http, "MAX_CHECKED_DOCUMENTS", 2)
    page = await world.get(world.member, "documents")
    assert (sorted(names(page)), page["total"]) == (["b.pdf", "d.pdf", "failed.pdf"], None)


async def test_collection_counts_and_documents_match(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def counts(user: Any) -> dict[str, tuple[int, int]]:
        body = await world.get(user, "collections")
        return {c["name"]: (c["document_count"], c["indexed_count"]) for c in body["items"]}

    assert await counts(world.admin) == {"Files": (5, 4), "Empty": (0, 0)}
    assert await counts(world.member) == {"Files": (3, 2), "Empty": (0, 0)}

    path = f"collections/{world.collection_id}"
    assert (await world.get(world.member, path))["document_count"] == 3
    listed = await world.get(world.member, f"{path}/documents", limit=2)
    assert (len(listed["items"]), listed["total"]) == (2, 3)
    assert (await world.get(world.admin, f"{path}/documents"))["total"] == 5
    stale = await world.get(world.member, f"{path}/documents", freshness="stale")
    assert (stale["items"], stale["total"]) == ([], 0)
    empty = await world.get(world.member, f"collections/{world.empty_id}/documents")
    assert empty["total"] == 0

    monkeypatch.setattr(listable_documents, "MAX_CHECKED_DOCUMENTS", 2)
    assert (await counts(world.member))["Files"] == (5, 4)


async def test_repository_without_collections(db_session: AsyncSession) -> None:
    _, org, _ = await _seed_principal(db_session)
    rows = await CollectionRepository().list_member_access_rows(
        db_session, organization_id=org.id, collection_ids=[]
    )
    assert rows == []
