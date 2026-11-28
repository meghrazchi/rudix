"""Collection scopes for API keys and service-account tokens (1.0.0, R10-01).

``collections:read`` grants the collection reads, ``collections:write`` the reads plus create,
update, delete, and document membership. Writes record the acting user, so service-account
tokens and API keys whose creator is gone get ``403 CREDENTIAL_NOT_LINKED_TO_USER``.
Organisation isolation and the resource checks apply to credentials as they do to users.
``both_dialects``: the PostgreSQL run enforces the foreign keys and RLS.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_query_api import (
    _auth_headers,
    _seed_user_for_org,
    chat_query_client,  # noqa: F401  (fixture)
)
from test_documents_upload_api import FakeProcessDocumentTask
from test_public_api_quickstart import PDF_BYTES, ingestion_fakes  # noqa: F401  (fixture)

from app.auth.credential_scopes import (
    CREDENTIAL_NOT_LINKED_TO_USER_DETAIL,
    CREDENTIAL_SCOPE_DENIED_DETAIL,
    require_permission_or_scopes,
    require_scopes_for_credentials,
)
from app.auth.token_codec import create_app_access_token
from app.domains.api_keys.services.api_keys_service import ApiKeysService
from app.domains.service_accounts.services.service_accounts_service import (
    ServiceAccountsService,
)
from app.models.api_key import ApiKey
from app.models.collection import Collection
from app.models.enums import OrganizationRole
from app.models.organization import Organization
from app.models.permissions import PermissionType

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]

COLLECTIONS = "/api/v1/collections"


async def _user_headers(
    db_session: AsyncSession, role: OrganizationRole = OrganizationRole.owner
) -> tuple[dict[str, str], UUID, UUID]:
    """A user in a fresh organisation (unique names: PostgreSQL enforces them)."""
    suffix = uuid4().hex[:8]
    organization = Organization(name=f"Scopes {suffix}", slug=f"scopes-{suffix}")
    db_session.add(organization)
    await db_session.flush()
    user = await _seed_user_for_org(db_session, organization=organization, role=role)
    token = create_app_access_token(
        subject=user.external_auth_id,
        organization_id=str(organization.id),
        expires_in_seconds=600,
    )
    headers = _auth_headers(token=token, organization_id=str(organization.id))
    return headers, organization.id, user.id


async def _api_key(client: AsyncClient, owner: dict[str, str], scopes: list[str]) -> dict[str, str]:
    created = await client.post(
        "/api/v1/admin/api-keys", headers=owner, json={"name": "integration", "scopes": scopes}
    )
    assert created.status_code == 201, created.text
    return {"Authorization": f"Bearer {created.json()['raw_key']}"}


async def _service_account(
    client: AsyncClient, owner: dict[str, str], scopes: list[str]
) -> dict[str, str]:
    account = await client.post(
        "/api/v1/admin/service-accounts", headers=owner, json={"name": "ci", "scopes": scopes}
    )
    assert account.status_code == 201, account.text
    token = await client.post(
        f"/api/v1/admin/service-accounts/{account.json()['id']}/tokens",
        headers=owner,
        json={"name": "ci-token"},
    )
    assert token.status_code == 201, token.text
    return {"Authorization": f"Bearer {token.json()['raw_token']}"}


async def _create_collection(client: AsyncClient, headers: dict[str, str], name: str) -> str:
    response = await client.post(COLLECTIONS, headers=headers, json={"name": name})
    assert response.status_code == 201, response.text
    return str(response.json()["collection_id"])


async def _upload(client: AsyncClient, headers: dict[str, str]) -> str:
    response = await client.post(
        "/api/v1/documents/upload",
        headers=headers,
        files={"file": ("handbook.pdf", PDF_BYTES, "application/pdf")},
    )
    assert response.status_code == 201, response.text
    return str(response.json()["document_id"])


def _assert_error(response: Response, status_code: int, message: str) -> None:
    assert response.status_code == status_code, response.text
    assert response.json()["error"]["message"] == message


def _assert_scope_denied(response: Response) -> None:
    _assert_error(response, 403, CREDENTIAL_SCOPE_DENIED_DETAIL)


def _assert_not_linked(response: Response) -> None:
    _assert_error(response, 403, CREDENTIAL_NOT_LINKED_TO_USER_DETAIL)
    assert response.json()["error"]["code"] == "CREDENTIAL_NOT_LINKED_TO_USER"


async def _count_collections(db_session: AsyncSession, organization_id: UUID) -> int:
    stmt = (
        select(func.count())
        .select_from(Collection)
        .where(Collection.organization_id == organization_id, Collection.is_archived.is_(False))
    )
    return int((await db_session.execute(stmt)).scalar_one())


def test_scopes_map_to_collection_permissions() -> None:
    read = ApiKeysService.scopes_to_permissions(["collections:read"])
    assert read == frozenset({PermissionType.collections_view})
    write = ServiceAccountsService.scopes_to_permissions(["collections:write"])
    assert write == frozenset(
        {
            PermissionType.collections_view,
            PermissionType.collections_create,
            PermissionType.collections_manage,
            PermissionType.collections_delete,
        }
    )
    with pytest.raises(ValueError):
        require_scopes_for_credentials(" ")
    with pytest.raises(ValueError):
        require_permission_or_scopes()


async def test_read_scope_reads_and_cannot_write(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,  # noqa: F811
) -> None:
    owner, _, _ = await _user_headers(db_session)
    collection_id = await _create_collection(chat_query_client, owner, "Handbooks")
    document_id = await _upload(chat_query_client, owner)
    added = await chat_query_client.post(
        f"{COLLECTIONS}/{collection_id}/documents",
        headers=owner,
        json={"document_id": document_id},
    )
    assert added.status_code == 201, added.text
    key = await _api_key(chat_query_client, owner, ["collections:read"])

    listed = await chat_query_client.get(f"{COLLECTIONS}?limit=5&offset=0", headers=key)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [item["collection_id"] for item in body["items"]] == [collection_id]
    assert (body["total"], body["limit"], body["offset"]) == (1, 5, 0)

    detail = await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=key)
    assert detail.status_code == 200, detail.text
    documents = await chat_query_client.get(
        f"{COLLECTIONS}/{collection_id}/documents?limit=3&offset=0", headers=key
    )
    assert documents.status_code == 200, documents.text
    assert [item["document_id"] for item in documents.json()["items"]] == [document_id]
    assert (documents.json()["limit"], documents.json()["offset"]) == (3, 0)

    _assert_scope_denied(await chat_query_client.post(COLLECTIONS, headers=key, json={"name": "x"}))
    _assert_scope_denied(
        await chat_query_client.patch(
            f"{COLLECTIONS}/{collection_id}", headers=key, json={"name": "y"}
        )
    )
    _assert_scope_denied(
        await chat_query_client.delete(f"{COLLECTIONS}/{collection_id}", headers=key)
    )
    _assert_scope_denied(
        await chat_query_client.post(
            f"{COLLECTIONS}/{collection_id}/documents",
            headers=key,
            json={"document_id": document_id},
        )
    )
    _assert_scope_denied(
        await chat_query_client.delete(
            f"{COLLECTIONS}/{collection_id}/documents/{document_id}", headers=key
        )
    )


async def test_key_without_collection_scope_is_refused(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, _, _ = await _user_headers(db_session)
    collection_id = await _create_collection(chat_query_client, owner, "Policies")
    key = await _api_key(chat_query_client, owner, ["documents:read"])
    for path in (
        COLLECTIONS,
        f"{COLLECTIONS}/{collection_id}",
        f"{COLLECTIONS}/{collection_id}/documents",
    ):
        _assert_scope_denied(await chat_query_client.get(path, headers=key))


async def test_write_scope_manages_collections_as_the_creator(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,  # noqa: F811
) -> None:
    owner, organization_id, owner_id = await _user_headers(db_session)
    document_id = await _upload(chat_query_client, owner)
    key = await _api_key(chat_query_client, owner, ["collections:write"])

    created = await chat_query_client.post(COLLECTIONS, headers=key, json={"name": "Contracts"})
    assert created.status_code == 201, created.text
    collection_id = created.json()["collection_id"]
    # The key acts for the member who created it.
    assert created.json()["owner_id"] == str(owner_id)

    renamed = await chat_query_client.patch(
        f"{COLLECTIONS}/{collection_id}", headers=key, json={"name": "Signed contracts"}
    )
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Signed contracts"
    added = await chat_query_client.post(
        f"{COLLECTIONS}/{collection_id}/documents", headers=key, json={"document_id": document_id}
    )
    assert added.status_code == 201, added.text
    removed = await chat_query_client.delete(
        f"{COLLECTIONS}/{collection_id}/documents/{document_id}", headers=key
    )
    assert removed.status_code == 204, removed.text
    deleted = await chat_query_client.delete(f"{COLLECTIONS}/{collection_id}", headers=key)
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == {"collection_id": collection_id, "archived": True}
    assert await _count_collections(db_session, organization_id) == 0


async def test_service_account_reads_but_cannot_write(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, organization_id, _ = await _user_headers(db_session)
    collection_id = await _create_collection(chat_query_client, owner, "Shared")
    svc = await _service_account(chat_query_client, owner, ["collections:write"])

    listed = await chat_query_client.get(COLLECTIONS, headers=svc)
    assert listed.status_code == 200, listed.text
    assert [item["collection_id"] for item in listed.json()["items"]] == [collection_id]
    detail = await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=svc)
    assert detail.status_code == 200, detail.text

    _assert_not_linked(await chat_query_client.post(COLLECTIONS, headers=svc, json={"name": "n"}))
    _assert_not_linked(
        await chat_query_client.patch(
            f"{COLLECTIONS}/{collection_id}", headers=svc, json={"name": "m"}
        )
    )
    _assert_not_linked(
        await chat_query_client.delete(f"{COLLECTIONS}/{collection_id}", headers=svc)
    )
    assert await _count_collections(db_session, organization_id) == 1


async def test_key_whose_creator_is_gone_cannot_write(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, organization_id, _ = await _user_headers(db_session)
    created = await chat_query_client.post(
        "/api/v1/admin/api-keys",
        headers=owner,
        json={"name": "orphan", "scopes": ["collections:write"]},
    )
    assert created.status_code == 201, created.text
    await db_session.execute(
        update(ApiKey).where(ApiKey.id == UUID(created.json()["id"])).values(created_by_id=None)
    )
    await db_session.commit()
    key = {"Authorization": f"Bearer {created.json()['raw_key']}"}
    _assert_not_linked(await chat_query_client.post(COLLECTIONS, headers=key, json={"name": "o"}))
    assert await _count_collections(db_session, organization_id) == 0


async def test_key_of_another_organisation_sees_nothing(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    ingestion_fakes: FakeProcessDocumentTask,  # noqa: F811
) -> None:
    owner_a, organization_a, _ = await _user_headers(db_session)
    collection_id = await _create_collection(chat_query_client, owner_a, "Org A only")
    document_id = await _upload(chat_query_client, owner_a)
    owner_b, _, _ = await _user_headers(db_session)
    key_b = await _api_key(chat_query_client, owner_b, ["collections:write"])
    # The organisation header is ignored for credentials: the key stays in organisation B.
    key_b_with_header = {**key_b, "X-Organization-ID": str(organization_a)}

    for headers in (key_b, key_b_with_header):
        listed = await chat_query_client.get(COLLECTIONS, headers=headers)
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"] == []
        assert listed.json()["total"] == 0
        for response in (
            await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=headers),
            await chat_query_client.get(
                f"{COLLECTIONS}/{collection_id}/documents", headers=headers
            ),
            await chat_query_client.patch(
                f"{COLLECTIONS}/{collection_id}", headers=headers, json={"name": "taken"}
            ),
            await chat_query_client.post(
                f"{COLLECTIONS}/{collection_id}/documents",
                headers=headers,
                json={"document_id": document_id},
            ),
            await chat_query_client.delete(
                f"{COLLECTIONS}/{collection_id}/documents/{document_id}", headers=headers
            ),
            await chat_query_client.delete(f"{COLLECTIONS}/{collection_id}", headers=headers),
        ):
            _assert_error(response, 404, "Collection not found")

    still_there = await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=owner_a)
    assert still_there.status_code == 200, still_there.text
    assert still_there.json()["name"] == "Org A only"
    members = await chat_query_client.get(
        f"{COLLECTIONS}/{collection_id}/documents", headers=owner_a
    )
    assert members.json()["total"] == 0


async def test_admin_only_collection_stays_hidden_from_a_key(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, organization_id, _ = await _user_headers(db_session)
    organization = await db_session.get(Organization, organization_id)
    assert organization is not None
    admin = await _seed_user_for_org(
        db_session, organization=organization, role=OrganizationRole.admin
    )
    admin_token = create_app_access_token(
        subject=admin.external_auth_id,
        organization_id=str(organization_id),
        expires_in_seconds=600,
    )
    admin_headers = _auth_headers(token=admin_token, organization_id=str(organization_id))
    created = await chat_query_client.post(
        COLLECTIONS, headers=admin_headers, json={"name": "Board", "access_policy": "admin_only"}
    )
    assert created.status_code == 201, created.text
    collection_id = created.json()["collection_id"]
    # The key acts for its (owner) creator but carries no organisation role, so the
    # collection's access policy applies to it as to a non-admin member.
    owner_view = await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=owner)
    assert owner_view.status_code == 200, owner_view.text
    key = await _api_key(chat_query_client, owner, ["collections:read"])
    listed = await chat_query_client.get(COLLECTIONS, headers=key)
    assert listed.status_code == 200, listed.text
    assert listed.json()["items"] == []
    _assert_error(
        await chat_query_client.get(f"{COLLECTIONS}/{collection_id}", headers=key),
        404,
        "Collection not found",
    )


async def test_user_behaviour_is_unchanged(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, _, _ = await _user_headers(db_session)
    collection_id = await _create_collection(chat_query_client, owner, "Team")
    viewer, _, _ = await _user_headers(db_session, role=OrganizationRole.viewer)
    listed = await chat_query_client.get(COLLECTIONS, headers=owner)
    assert listed.status_code == 200, listed.text
    assert (listed.json()["limit"], listed.json()["offset"]) == (20, 0)
    # A viewer has no collections:create permission: the user check is require_permission.
    refused = await chat_query_client.post(COLLECTIONS, headers=viewer, json={"name": "v"})
    assert refused.status_code == 403, refused.text
    assert refused.json()["error"]["message"] != CREDENTIAL_SCOPE_DENIED_DETAIL
    # The viewer of another organisation still reads its own (empty) list.
    viewer_list = await chat_query_client.get(COLLECTIONS, headers=viewer)
    assert viewer_list.status_code == 200, viewer_list.text
    assert collection_id not in [item["collection_id"] for item in viewer_list.json()["items"]]


async def test_unknown_scope_is_rejected(
    chat_query_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    owner, _, _ = await _user_headers(db_session)
    for path in ("/api/v1/admin/api-keys", "/api/v1/admin/service-accounts"):
        response = await chat_query_client.post(
            path, headers=owner, json={"name": "bad", "scopes": ["collections:admin"]}
        )
        assert response.status_code == 422, (path, response.text)
        assert response.json()["error"]["code"] == "VALIDATION_ERROR"
