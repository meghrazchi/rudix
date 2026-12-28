# ruff: noqa: I001
"""Scope labels (1.9.0, R19-01): API, assignments, resolution, isolation, migration."""

from tests.cov_http3_support import seed_org, seed_user

from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from httpx import AsyncClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai_security.errors import ConflictError, ForbiddenError
from app.domains.ai_security.repositories.data_scopes import DataScopeRepository
from app.domains.ai_security.schemas.data_scopes import DataScopeCreateRequest
from app.domains.ai_security.services.data_scope_service import DataScopeService
from app.domains.ai_security.services.scope_resolver import resolve_document_labels
from app.domains.api_keys.schemas.api_keys import CreateApiKeyRequest
from app.domains.bots.schemas.bots import BotInstallationConfig
from app.domains.bots.services.channel_scopes import (
    ChannelScopeValidationError,
    validate_scope_targets,
)
from app.domains.service_accounts.schemas.service_accounts import CreateServiceAccountRequest
from app.interfaces.http import ai_security_common as common
from app.models.usage import AuditLog
from app.models.connector_source import SourceDocument
from app.models.data_scope import DataScopeAssignment, DataScopeLabel, DataScopeMetadataRule
from app.models.enums import OrganizationRole
from app.models.metadata import DocumentMetadata, MetadataField
from app.models.permissions import PERMISSION_CATALOG, ROLE_PERMISSIONS
from tests.ai_security_support import (
    FakePostgresOp,
    load_migration,
    make_collection,
    make_document,
    make_label,
    make_org,
    make_source,
)
from fastapi import HTTPException, Request
from app.auth.models import AuthenticatedPrincipal

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/data-scopes"
ACME = {"scope_type": "customer", "scope_value": "acme", "display_name": "Acme"}


async def _field(session: AsyncSession, org_id: UUID, name: str = "customer") -> MetadataField:
    field = MetadataField(
        organization_id=org_id, name=name, display_name=name, field_type="multi_select"
    )
    session.add(field)
    await session.flush()
    return field


async def test_create_read_update_and_audit(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    user, headers = await seed_user(db_session, org, OrganizationRole.security_admin)
    source, _ = await make_source(db_session, org)
    field = await _field(db_session, org.id)
    rule = {"field_id": str(field.id), "match_value": " Acme Inc "}
    created = await cov_client.post(
        BASE,
        headers=headers,
        json={**ACME, "external_source_ids": [str(source.id)], "metadata_rules": [rule, rule]},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["external_source_ids"] == [str(source.id)]
    assert body["metadata_rules"] == [{"field_id": str(field.id), "match_value": "Acme Inc"}]
    assert body["collection_count"] == 0 and body["is_active"] is True

    duplicate = await cov_client.post(BASE, headers=headers, json=ACME)
    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["code"] == "data_scope_exists"

    url = f"{BASE}/{body['id']}"
    kept = await cov_client.put(url, headers=headers, json={"display_name": "ACME"})
    assert kept.json()["external_source_ids"] == [str(source.id)]
    assert len(kept.json()["metadata_rules"]) == 1
    cleared = await cov_client.put(
        url,
        headers=headers,
        json={
            "display_name": "ACME",
            "is_active": False,
            "external_source_ids": [],
            "metadata_rules": [],
        },
    )
    assert cleared.status_code == 200
    read = (await cov_client.get(url, headers=headers)).json()
    assert (read["display_name"], read["is_active"]) == ("ACME", False)
    assert read["external_source_ids"] == [] and read["metadata_rules"] == []

    audits = (
        await db_session.execute(select(AuditLog.action).where(AuditLog.user_id == user.id))
    ).scalars()
    assert sorted(audits) == [
        "ai_security.data_scope.created",
        "ai_security.data_scope.updated",
        "ai_security.data_scope.updated",
    ]


async def test_list_pages_by_keyset_and_filters_by_type(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)
    for value in ("a", "b", "c"):
        await make_label(db_session, org, value)
    await make_label(db_session, org, "eu", scope_type="region")
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(3):
        params: dict[str, Any] = {"scope_type": "customer", "limit": 1}
        if cursor:
            params["cursor"] = cursor
        page = (await cov_client.get(BASE, headers=headers, params=params)).json()
        seen += [item["scope_value"] for item in page["items"]]
        cursor = page["next_cursor"]
    assert sorted(seen) == ["a", "b", "c"] and cursor is None
    assert len((await cov_client.get(BASE, headers=headers)).json()["items"]) == 4
    bad = await cov_client.get(BASE, headers=headers, params={"cursor": "nope"})
    assert bad.status_code == 400


async def test_collection_labels_replace_and_limits(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org = await seed_org(db_session)
    user, headers = await seed_user(db_session, org, OrganizationRole.owner)
    collection = await make_collection(db_session, org, user)
    one, two = [await make_label(db_session, org, value) for value in ("one", "two")]
    url = f"/api/v1/collections/{collection.id}/scope-labels"
    for wanted in ([one], [one, two], [two], [two], []):
        response = await cov_client.put(
            url, headers=headers, json={"label_ids": [str(item.id) for item in wanted]}
        )
        assert response.status_code == 200
        assert [i["scope_value"] for i in response.json()["labels"]] == [
            item.scope_value for item in wanted
        ]
    assert (await cov_client.get(url, headers=headers)).json()["labels"] == []
    unknown = await cov_client.put(url, headers=headers, json={"label_ids": [str(uuid4())]})
    assert unknown.json()["detail"]["code"] == "unknown_label"
    monkeypatch.setattr(settings, "ai_security_max_labels_per_target", 1)
    both = {"label_ids": [str(one.id), str(two.id)]}
    assert (await cov_client.put(url, headers=headers, json=both)).status_code == 422
    monkeypatch.setattr(settings, "ai_security_max_scope_labels", 2)
    full = await cov_client.post(BASE, headers=headers, json=ACME)
    assert full.json()["detail"]["code"] == "data_scope_limit"


async def test_a_concurrent_label_change_is_a_conflict(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    collection = await make_collection(db_session, org, user)
    label = await make_label(db_session, org, "one")
    repository = DataScopeRepository()
    repository.replace_collection_labels = AsyncMock(  # type: ignore[method-assign]
        side_effect=IntegrityError("insert", {}, Exception("duplicate"))
    )
    with pytest.raises(ConflictError):
        await DataScopeService(repository).set_collection_labels(
            db_session,
            organization_id=org.id,
            user_id=user.id,
            collection_id=collection.id,
            label_ids=[label.id],
            request_id=None,
        )


@pytest.mark.isolation
async def test_other_organizations_are_invisible_and_unassignable(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    org = await seed_org(db_session)
    _, headers = await seed_user(db_session, org, OrganizationRole.security_admin)
    other, other_user = await make_org(db_session, "Other")
    label = await make_label(db_session, other, "acme")
    collection = await make_collection(db_session, other, other_user)
    source, _ = await make_source(db_session, other)
    field = await _field(db_session, other.id)

    assert (await cov_client.get(BASE, headers=headers)).json()["items"] == []
    url = f"{BASE}/{label.id}"
    assert (await cov_client.get(url, headers=headers)).status_code == 404
    update = await cov_client.put(url, headers=headers, json={"display_name": "x"})
    assert update.status_code == 404
    labels_url = f"/api/v1/collections/{collection.id}/scope-labels"
    assert (await cov_client.get(labels_url, headers=headers)).status_code == 404
    put = await cov_client.put(labels_url, headers=headers, json={"label_ids": []})
    assert put.status_code == 404
    for extra, code in (
        ({"external_source_ids": [str(source.id)]}, "unknown_source"),
        ({"metadata_rules": [{"field_id": str(field.id), "match_value": "x"}]}, "unknown_field"),
    ):
        response = await cov_client.post(BASE, headers=headers, json={**ACME, **extra})
        assert (response.status_code, response.json()["detail"]["code"]) == (422, code)


async def test_roles_and_credentials(cov_client: AsyncClient, db_session: AsyncSession) -> None:
    org = await seed_org(db_session)
    expected = {
        OrganizationRole.owner: (200, 201),
        OrganizationRole.admin: (200, 403),
        OrganizationRole.security_admin: (200, 201),
        OrganizationRole.member: (403, 403),
        OrganizationRole.viewer: (403, 403),
        OrganizationRole.developer: (403, 403),
    }
    for role, (read, write) in expected.items():
        _, headers = await seed_user(db_session, org, role)
        assert (await cov_client.get(BASE, headers=headers)).status_code == read
        payload = {**ACME, "scope_value": role.value}
        response = await cov_client.post(BASE, headers=headers, json=payload)
        assert response.status_code == write, role
    assert (await cov_client.get(BASE)).status_code in {401, 403}

    permissions = {"ai_security:view", "ai_security:manage", "ai_security:view_content"}
    assert permissions <= {str(entry["permission"]) for entry in PERMISSION_CATALOG}
    holders = {
        permission: {r for r, held in ROLE_PERMISSIONS.items() if permission in held}
        for permission in permissions
    }
    assert holders == {
        "ai_security:view": {"owner", "admin", "security_admin"},
        "ai_security:manage": {"owner", "security_admin"},
        "ai_security:view_content": {"security_admin"},
    }
    for permission in permissions:
        with pytest.raises(ValidationError):
            CreateApiKeyRequest(name="k", scopes=[permission])
        with pytest.raises(ValidationError):
            CreateServiceAccountRequest(name="s", scopes=[permission])


@pytest.mark.parametrize(
    "bad",
    [
        {"scope_type": "Customer"},
        {"scope_value": "   "},
        {"display_name": ""},
        {"extra": 1},
    ],
)
def test_the_request_is_validated(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        DataScopeCreateRequest.model_validate({**ACME, **bad})


@pytest.mark.both_dialects
async def test_document_labels_are_the_union_of_all_sources(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    source, item_id = await make_source(db_session, org)
    plain = await make_document(db_session, org, user)
    direct = await make_document(db_session, org, user, connector_external_item_id=item_id)
    linked = await make_document(db_session, org, user)
    unlabelled = await make_document(db_session, org, user)
    db_session.add(
        SourceDocument(
            organization_id=org.id,
            external_item_id=item_id,
            document_id=linked.id,
            content_hash="a" * 64,
            sync_version=1,
        )
    )
    collection = await make_collection(db_session, org, user, [plain, direct])
    by_collection = await make_label(db_session, org, "acme", collections=[collection])
    inactive = await make_label(db_session, org, "old", collections=[collection], is_active=False)
    by_source = await make_label(db_session, org, "globex")
    by_text, by_json = [await make_label(db_session, org, value) for value in ("t", "j")]
    db_session.add(
        DataScopeAssignment(
            organization_id=org.id, label_id=by_source.id, external_source_id=source.id
        )
    )
    field = await _field(db_session, org.id)
    unruled = await _field(db_session, org.id, "other")
    db_session.add_all(
        [
            DocumentMetadata(
                document_id=plain.id, field_id=field.id, organization_id=org.id, value_text="T"
            ),
            DocumentMetadata(
                document_id=linked.id,
                field_id=field.id,
                organization_id=org.id,
                value_json=["J", 3],
            ),
            DocumentMetadata(
                document_id=unlabelled.id,
                field_id=unruled.id,
                organization_id=org.id,
                value_text="T",
            ),
            *(
                DataScopeMetadataRule(
                    organization_id=org.id, label_id=label.id, field_id=field.id, match_value=value
                )
                for label, value in ((by_text, "T"), (by_json, "J"), (inactive, "T"))
            ),
        ]
    )
    await db_session.flush()
    resolved = await resolve_document_labels(
        db_session,
        organization_id=org.id,
        document_ids=[plain.id, direct.id, linked.id, unlabelled.id, plain.id],
    )
    assert resolved == {
        plain.id: {by_collection.id, by_text.id},
        direct.id: {by_collection.id, by_source.id},
        linked.id: {by_source.id, by_json.id},
    }


@pytest.mark.isolation
async def test_resolution_ignores_other_organizations(db_session: AsyncSession) -> None:
    org, _ = await make_org(db_session)
    other, other_user = await make_org(db_session, "Other")
    document = await make_document(db_session, other, other_user)
    collection = await make_collection(db_session, other, other_user, [document])
    await make_label(db_session, other, "acme", collections=[collection])
    resolved = await resolve_document_labels(
        db_session, organization_id=org.id, document_ids=[document.id]
    )
    assert resolved == {}
    assert await resolve_document_labels(db_session, organization_id=org.id, document_ids=[]) == {}


async def test_bot_channel_label_must_belong_to_the_organization(db_session: AsyncSession) -> None:
    org, user = await make_org(db_session)
    other, _ = await make_org(db_session, "Other")
    collection = await make_collection(db_session, org, user)
    own = await make_label(db_session, org, "acme")
    foreign = await make_label(db_session, other, "acme")

    def config(label_id: UUID) -> BotInstallationConfig:
        scope = {
            "channel_id": "C1",
            "collection_ids": [str(collection.id)],
            "scope_label_id": str(label_id),
        }
        return BotInstallationConfig.model_validate({"channel_scopes": [scope]})

    await validate_scope_targets(db_session, organization_id=org.id, config=config(own.id))
    with pytest.raises(ChannelScopeValidationError) as error:
        await validate_scope_targets(db_session, organization_id=org.id, config=config(foreign.id))
    assert (error.value.code, error.value.ids) == ("unknown_scope_label", [str(foreign.id)])


async def test_repository_shortcuts_for_empty_input(db_session: AsyncSession) -> None:
    assert (
        await DataScopeRepository().existing_label_ids(
            db_session, organization_id=uuid4(), label_ids=[]
        )
        == set()
    )


def test_http_helpers_refuse_a_broken_principal() -> None:
    broken = AuthenticatedPrincipal(user_id="x", organization_id="y", roles=[], auth_provider="app")
    for helper in (common.organization_uuid, common.user_uuid):
        with pytest.raises(HTTPException) as error:
            helper(broken)
        assert error.value.status_code == 403
    bare = Request({"type": "http", "headers": []})
    assert common.request_id(bare) is None
    bare.state.request_id = "r1"
    assert common.request_id(bare) == "r1"
    with pytest.raises(HTTPException) as mapped, common.http_errors():
        raise ForbiddenError("no", "Not allowed")
    assert mapped.value.status_code == 403


def test_migration_matches_the_models_and_rolls_back() -> None:
    migration = load_migration("20261220_0001_data_scope_labels")
    engine = sa.create_engine("sqlite://")
    models = {
        m.__tablename__: m.__table__
        for m in (DataScopeLabel, DataScopeAssignment, DataScopeMetadataRule)
    }
    with engine.begin() as connection:
        metadata = sa.MetaData()
        for name in (
            "organizations",
            "users",
            "collections",
            "external_sources",
            "metadata_fields",
        ):
            sa.Table(name, metadata, sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True))
        metadata.create_all(connection)
        with Operations.context(MigrationContext.configure(connection)):
            migration.upgrade()
            inspector = sa.inspect(connection)
            for name, table in models.items():
                columns = {c["name"]: c["nullable"] for c in inspector.get_columns(name)}
                assert columns == {c.name: c.nullable for c in table.columns}
                assert {i["name"] for i in inspector.get_indexes(name)} == {
                    i.name for i in table.indexes
                }
            migration.downgrade()
            assert not set(models) & set(sa.inspect(connection).get_table_names())


def test_migration_applies_the_strict_policy_on_postgresql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = load_migration("20261220_0001_data_scope_labels")
    fake = FakePostgresOp()
    monkeypatch.setattr(migration, "op", fake)
    migration.upgrade()
    assert fake.statements[0] == "SET LOCAL lock_timeout = '5s'"
    for table in migration.STRICT_TABLES:
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in fake.statements
    fake.statements.clear()
    migration.downgrade()
    assert sum(s.startswith("DROP POLICY") for s in fake.statements) == 3
