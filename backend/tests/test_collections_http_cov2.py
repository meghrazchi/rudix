# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from starlette.datastructures import Headers
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import AuthenticatedPrincipal
from app.domains.collections.schemas.collections import (
    DynamicRuleSet,
    SetCollectionRulesRequest,
    UpdateCollectionRequest,
)
from app.interfaces.http import collections as coll_http
from app.models.collection import Collection
from app.models.enums import OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/collections"
RULES = {
    "logic": "and",
    "conditions": [{"field": "file_type", "operator": "eq", "value": "pdf"}],
}


async def _collection(
    db: AsyncSession, org_id: object, owner_id: object, **kw: object
) -> Collection:
    collection = Collection(
        organization_id=org_id, owner_id=owner_id, name=f"C-{uuid4().hex[:4]}", **kw
    )
    db.add(collection)
    await db.commit()
    return collection


@pytest.mark.asyncio
async def test_detail_ignores_a_corrupt_stored_rule_schema(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    admin, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    collection = await _collection(
        db_session,
        org.id,
        admin.id,
        is_dynamic=True,
        rule_schema={"unexpected": "shape"},
    )
    resp = await cov_client.get(f"{BASE}/{collection.id}", headers=headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["collection_id"] == str(collection.id)
    assert resp.json()["rule_schema"] is None


@pytest.mark.asyncio
async def test_unknown_collections_are_404_for_policy_rules_and_refresh(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    missing = uuid4()
    policy = await cov_client.put(
        f"{BASE}/{missing}/access-policy", headers=headers, json={"access_policy": "org_wide"}
    )
    assert (policy.status_code, policy.json()["detail"]) == (404, "Collection not found")
    rules = await cov_client.put(
        f"{BASE}/{missing}/rules", headers=headers, json={"rule_schema": RULES}
    )
    assert (rules.status_code, rules.json()["detail"]) == (404, "Collection not found")
    refresh = await cov_client.post(f"{BASE}/{missing}/rules/refresh", headers=headers)
    assert (refresh.status_code, refresh.json()["detail"]) == (404, "Collection not found")


def _principal(user: object, org: object, role: str) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=str(user.id),  # type: ignore[attr-defined]
        organization_id=str(org.id),  # type: ignore[attr-defined]
        roles=[role],
        auth_provider="app",
    )


@pytest.mark.asyncio
async def test_non_owner_without_admin_role_cannot_edit_collection_or_rules(
    db_session: AsyncSession,
) -> None:
    """A custom role may carry collections:manage without being an admin or the owner."""
    admin, org, _ = await seed_principal(db_session, OrganizationRole.admin)
    editor, _ = await seed_user(db_session, org, OrganizationRole.member)
    collection = await _collection(db_session, org.id, admin.id, access_policy="org_wide")
    principal = _principal(editor, org, "member")
    request = SimpleNamespace(state=SimpleNamespace(), headers=Headers({}))

    with pytest.raises(HTTPException) as rename:
        await coll_http.update_collection(
            request,  # type: ignore[arg-type]
            str(collection.id),
            UpdateCollectionRequest(name="Hijacked"),
            principal,
            db_session,
        )
    assert rename.value.status_code == 403
    assert rename.value.detail == "Only the collection owner or an admin may edit this collection"

    with pytest.raises(HTTPException) as rules:
        await coll_http.set_collection_rules(
            request,  # type: ignore[arg-type]
            str(collection.id),
            SetCollectionRulesRequest(rule_schema=DynamicRuleSet.model_validate(RULES)),
            principal,
            db_session,
        )
    assert rules.value.status_code == 403
    assert rules.value.detail == "Only the collection owner or an admin may set rules"
    await db_session.refresh(collection)
    assert collection.name != "Hijacked"
    assert collection.is_dynamic is False
