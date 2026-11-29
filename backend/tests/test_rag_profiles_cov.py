# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.interfaces.http import rag_profiles as rp
from app.models.collection import Collection
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/rag-profiles"


def test_guards() -> None:
    good = uuid4()

    def principal(org: str | None, user: str) -> AuthenticatedPrincipal:
        return AuthenticatedPrincipal(user_id=user, organization_id=org, auth_provider="test")

    assert rp._org_id(principal(str(good), str(good))) == good
    for org, detail in ((None, "No active organization"), ("x", "Invalid organization")):
        with pytest.raises(HTTPException) as exc:
            rp._org_id(principal(org, str(good)))
        assert exc.value.status_code == 403 and detail in exc.value.detail
    with pytest.raises(HTTPException) as exc:
        rp._user_id(principal(str(good), "bad"))
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        rp._parse_uuid("bad", "RAG profile")
    assert exc.value.status_code == 404 and exc.value.detail == "RAG profile not found"


async def _profile(client: AsyncClient, headers: dict[str, str], name: str, **kw: object) -> str:
    r = await client.post(BASE, headers=headers, json={"name": name, "config": {}, **kw})
    assert r.status_code == 201, r.text
    return str(r.json()["profile_id"])


@pytest.mark.asyncio
async def test_unknown_profile_ids_return_404_everywhere(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    pid = await _profile(cov_client, headers, "Mine")
    _, _, other_headers = await seed_principal(db_session, OrganizationRole.admin)

    for target, caller in ((str(uuid4()), headers), ("junk", headers), (pid, other_headers)):
        url = f"{BASE}/{target}"
        assert (await cov_client.get(url, headers=caller)).status_code == 404
        assert (await cov_client.patch(url, headers=caller, json={"name": "x"})).status_code == 404
        assert (await cov_client.post(f"{url}/archive", headers=caller)).status_code == 404
        assert (await cov_client.post(f"{url}/unarchive", headers=caller)).status_code == 404
        assert (await cov_client.post(f"{url}/set-default", headers=caller)).status_code == 404
        assert (await cov_client.get(f"{url}/versions", headers=caller)).status_code == 404
        r = await cov_client.post(f"{url}/rollback", headers=caller, json={"version_number": 1})
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_archive_unarchive_and_default_conflicts(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    default_id = await _profile(cov_client, headers, "Default", set_as_default=True)
    other_id = await _profile(cov_client, headers, "Other")

    r = await cov_client.post(f"{BASE}/{other_id}/unarchive", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "RAG profile is not archived"
    r = await cov_client.post(f"{BASE}/{default_id}/archive", headers=headers)
    assert r.status_code == 409 and "default profile" in r.json()["detail"]

    assert (await cov_client.post(f"{BASE}/{other_id}/archive", headers=headers)).status_code == 200
    r = await cov_client.post(f"{BASE}/{other_id}/archive", headers=headers)
    assert r.status_code == 409 and r.json()["detail"] == "RAG profile is already archived"
    r = await cov_client.post(f"{BASE}/{other_id}/set-default", headers=headers)
    assert r.status_code == 409 and "archived profile as default" in r.json()["detail"]
    r = await cov_client.post(
        f"{BASE}/{other_id}/rollback", headers=headers, json={"version_number": 1}
    )
    assert r.status_code == 409 and r.json()["detail"] == "Archived profiles cannot be rolled back"

    # setting the current default again is an idempotent no-op
    r = await cov_client.post(f"{BASE}/{default_id}/set-default", headers=headers)
    assert r.status_code == 200 and r.json()["is_default"] is True


@pytest.mark.asyncio
async def test_rollback_missing_version_and_resolve_with_collection(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    pid = await _profile(cov_client, headers, "Versioned")

    r = await cov_client.post(
        f"{BASE}/{pid}/rollback", headers=headers, json={"version_number": 99}
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "Version 99 not found for this profile"
    assert (
        await cov_client.post(f"{BASE}/{pid}/rollback", headers=headers, json={"version_number": 0})
    ).status_code == 422

    r = await cov_client.get(f"{BASE}/resolve", headers=headers, params={"collection_id": "bad"})
    assert r.status_code == 404 and r.json()["detail"] == "Collection not found"
    r = await cov_client.get(
        f"{BASE}/resolve", headers=headers, params={"collection_id": str(uuid4())}
    )
    assert r.status_code == 200
    assert r.json()["source"] in {"system_default", "org_default"}
    if r.json()["profile_id"] == "system":
        assert r.json()["version"] == 0 and r.json()["name"] == "System Default"
    _ = org


@pytest.mark.asyncio
async def test_collection_override_error_paths(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    collection = Collection(organization_id=org.id, name="C", slug=f"c-{uuid4().hex[:8]}")
    db_session.add(collection)
    await db_session.flush()
    pid = await _profile(cov_client, headers, "ForCollection")
    base = f"{BASE}/overrides/collections"

    r = await cov_client.put(f"{base}/bad", headers=headers, json={"rag_profile_id": pid})
    assert r.status_code == 404 and r.json()["detail"] == "Collection not found"
    r = await cov_client.put(
        f"{base}/{collection.id}", headers=headers, json={"rag_profile_id": "bad"}
    )
    assert r.status_code == 404 and r.json()["detail"] == "RAG profile not found"
    r = await cov_client.put(
        f"{base}/{collection.id}", headers=headers, json={"rag_profile_id": str(uuid4())}
    )
    assert r.status_code == 404

    assert (await cov_client.delete(f"{base}/{collection.id}", headers=headers)).status_code == 404
    assert (await cov_client.delete(f"{base}/bad", headers=headers)).status_code == 404

    await cov_client.post(f"{BASE}/{pid}/archive", headers=headers)
    r = await cov_client.put(
        f"{base}/{collection.id}", headers=headers, json={"rag_profile_id": pid}
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Cannot assign an archived profile to a collection"
    assert (await cov_client.get(base, headers=headers)).json() == {"items": [], "total": 0}
