"""Source access end to end: a sync stores it, the policy enforces it, the report explains it."""

# ruff: noqa: I001
from tests.cov_http3_support import seed_principal, seed_user

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.citation_access import filter_chunks_by_cite_access
from app.application.chat.permission_fingerprint import compute_permission_fingerprint
from app.auth.authorization_service import AuthorizationService
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import (
    Action,
    DenyReason,
    PolicyEngine,
    ResourceContext,
    ResourceType,
    SourceAccess,
    SubjectContext,
)
from app.auth.resource_context_builder import (
    build_document_resource_context,
    build_document_resource_contexts_batch,
)
from app.auth.source_access import readable_item_ids, source_access_by_document
from app.core.config import settings
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
)
from app.domains.connectors.services.sync import access as access_module
from app.domains.connectors.services.sync.access import SyncAccessWriter
from app.domains.connectors.services.sync.context import BudgetSpentError, RunContext
from app.domains.connectors.services.sync.lease import LeaseLostError
from app.domains.documents.repositories.document_lookups import DocumentLookupRepository
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import (
    ExternalGroupMember,
    ExternalItemAccess,
    ExternalItemReader,
    ExternalPrincipal,
)
from app.models.connector_source import SourceDocument
from app.models.document import Document
from app.models.enums import DocumentStatus, OrganizationRole
from app.models.usage import AuditLog
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.connector_sync_support import (
    ScaleAdapter,
    Tenant,
    item_id,
    make_engine,
    queue_run,
    seed_tenant,
)

pytest_plugins = ["tests.cov_http3_support"]
both = pytest.mark.both_dialects

ANN = AccessPrincipal.user("u-ann", "ann@example.test")
BOB = AccessPrincipal.user("u-bob", "bob@example.test")
TEAM = AccessPrincipal.group("g-team")


@pytest.fixture(autouse=True)
def _offline() -> Iterator[None]:
    bridge = "app.domains.connectors.services.ingestion_bridge"
    with (
        patch("app.application.outbox._publish", return_value=None),
        patch(f"{bridge}._upload_to_storage", new=AsyncMock()),
    ):
        yield


@dataclass
class AccessAdapter(ScaleAdapter):
    """Every item is a page; ``access`` and ``groups`` are what the source reports."""

    access: dict[int, ItemAccess] = field(default_factory=dict)
    groups: dict[str, list[AccessPrincipal]] = field(default_factory=dict)
    group_error: Exception | None = None
    group_calls: list[list[str]] = field(default_factory=list)

    def make_item(self, index: int) -> NormalizedExternalItem:
        item = super().make_item(index)
        return item.model_copy(update={"access": self.access.get(index)})

    async def fetch_group_members(self, **kwargs: Any) -> list[GroupMembers]:
        self.group_calls.append(list(kwargs["group_ids"]))
        if self.group_error is not None:
            raise self.group_error
        return [GroupMembers(group_id=k, members=tuple(v)) for k, v in self.groups.items()]


class _OneSession:
    """A session factory over the test's own session."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    def __call__(self) -> Any:
        return self

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *_: Any) -> None: ...

    def begin(self) -> Any:
        return self

    def __getattr__(self, name: str) -> Any:
        return getattr(self.session, name)


async def _sync(
    session: AsyncSession, tenant: Tenant, adapter: Any, status: str = "completed"
) -> Any:
    run_id = await queue_run(_OneSession(session), tenant, full=True)
    result = await make_engine(adapter, with_bridge=True).run_sync(
        session, sync_run_id=run_id, organization_id=tenant.org_id
    )
    assert result.status == status, result.error_message
    return result


async def _member(
    session: AsyncSession, tenant: Tenant, email: str, role: str = "member"
) -> AuthenticatedPrincipal:
    user = User(organization_id=tenant.org_id, external_auth_id=f"x-{uuid4()}", email=email)
    session.add(user)
    await session.flush()
    session.add(OrganizationMember(organization_id=tenant.org_id, user_id=user.id, role=role))
    await session.flush()
    return AuthenticatedPrincipal(
        user_id=str(user.id), organization_id=str(tenant.org_id), roles=[role], auth_provider="app"
    )


async def _set_policy(session: AsyncSession, tenant: Tenant, policy: str) -> None:
    await session.execute(
        update(ConnectorConnection)
        .where(ConnectorConnection.id == tenant.connection_id)
        .values(source_access_policy=policy)
    )


async def _documents(session: AsyncSession, tenant: Tenant) -> dict[str, Document]:
    rows = await session.execute(
        select(ExternalItem.provider_item_id, Document)
        .join(Document, Document.connector_external_item_id == ExternalItem.id)
        .where(ExternalItem.organization_id == tenant.org_id)
    )
    return {provider_item_id: document for provider_item_id, document in rows}


async def _visible(
    session: AsyncSession,
    tenant: Tenant,
    principal: AuthenticatedPrincipal,
    collections: list[str] | None = None,
) -> set[int]:
    documents = await _documents(session, tenant)
    contexts = await build_document_resource_contexts_batch(
        session,
        documents=list(documents.values()),
        organization_id=tenant.org_id,
        subject_accessible_collection_ids=collections or [],
    )
    allowed = {
        context.resource_id
        for context in await AuthorizationService().filter_accessible_resources(
            principal, Action.view, contexts, session
        )
    }
    return {int(key[5:]) for key, doc in documents.items() if str(doc.id) in allowed}


def _adapter(tenant: Tenant, total: int, **kwargs: Any) -> AccessAdapter:
    return AccessAdapter(
        total=total,
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        page_size_override=50,
        file_every=1,
        **kwargs,
    )


async def _enforced(session: AsyncSession, total: int, **kwargs: Any) -> tuple[Tenant, Any]:
    tenant = await seed_tenant(session)
    await _set_policy(session, tenant, "enforced")
    adapter = _adapter(tenant, total, **kwargs)
    await _sync(session, tenant, adapter)
    return tenant, adapter


ACCESS = {
    0: ItemAccess.public(),
    1: ItemAccess.restricted([ANN]),
    2: ItemAccess.restricted([TEAM]),
    3: ItemAccess.unknown(),
    # 4 reports nothing.
    5: ItemAccess.restricted([]),
}


@both
async def test_each_person_sees_what_the_source_shows(db_session: AsyncSession) -> None:
    tenant, adapter = await _enforced(
        db_session, 6, access=ACCESS, groups={"g-team": [BOB], "g-other": [ANN]}
    )
    ann = await _member(db_session, tenant, "Ann@Example.test")
    bob = await _member(db_session, tenant, "bob@example.test")
    eve = await _member(db_session, tenant, "eve@example.test")
    admin = await _member(db_session, tenant, "root@example.test", role="admin")

    assert adapter.group_calls == [["g-team"]]
    assert await _visible(db_session, tenant, ann) == {0, 1}
    assert await _visible(db_session, tenant, bob) == {0, 2}
    assert await _visible(db_session, tenant, eve) == {0}
    assert await _visible(db_session, tenant, admin) == set(range(6))
    # The person who connected the source keeps items of unknown access, not restricted ones.
    await db_session.execute(
        update(ConnectorConnection)
        .where(ConnectorConnection.id == tenant.connection_id)
        .values(created_by_user_id=UUID(eve.user_id))
    )
    assert await _visible(db_session, tenant, eve) == {0, 3, 4}


@both
async def test_policy_decides_whether_access_is_enforced(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 6, access=ACCESS)
    eve = await _member(db_session, tenant, "eve@example.test")
    assert await _visible(db_session, tenant, eve) == {0}
    for policy in ("record_only", "open"):
        await _set_policy(db_session, tenant, policy)
        assert await _visible(db_session, tenant, eve) == set(range(6))


async def test_a_shared_collection_does_not_open_a_private_page(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 2, access={0: ItemAccess.restricted([ANN])})
    ann = await _member(db_session, tenant, "ann@example.test")
    eve = await _member(db_session, tenant, "eve@example.test")
    shared = Collection(organization_id=tenant.org_id, name="Shared", access_policy="org_wide")
    db_session.add(shared)
    await db_session.flush()
    document = (await _documents(db_session, tenant))[item_id(0)]
    db_session.add(CollectionDocument(collection_id=shared.id, document_id=document.id))
    await db_session.flush()

    assert await _visible(db_session, tenant, eve, [str(shared.id)]) == set()
    assert await _visible(db_session, tenant, ann, [str(shared.id)]) == {0}
    # Passing the source is not enough: the collection rule still applies.
    assert await _visible(db_session, tenant, ann) == set()


@both
async def test_revoked_access_ends_without_new_content(db_session: AsyncSession) -> None:
    access = {0: ItemAccess.restricted([ANN, BOB]), 1: ItemAccess.restricted([TEAM])}
    tenant, adapter = await _enforced(db_session, 2, access=access, groups={"g-team": [ANN, BOB]})
    ann = await _member(db_session, tenant, "ann@example.test")
    fingerprint = {
        "principal": ann,
        "organization_id": tenant.org_id,
        "user_id": UUID(ann.user_id),
        "user_roles": ["member"],
        "document_ids": None,
        "max_documents": 100,
    }
    await db_session.execute(update(Document).values(status=DocumentStatus.indexed.value))
    assert await _visible(db_session, tenant, ann) == {0, 1}
    before = await compute_permission_fingerprint(db_session, **fingerprint)

    adapter.access[0] = ItemAccess.restricted([BOB])
    adapter.groups = {"g-team": [BOB]}
    result = await _sync(db_session, tenant, adapter)

    assert result.items_upserted == 0
    assert await _visible(db_session, tenant, ann) == set()
    assert await compute_permission_fingerprint(db_session, **fingerprint) != before


async def test_unchanged_access_writes_nothing(db_session: AsyncSession) -> None:
    tenant, adapter = await _enforced(db_session, 6, access=ACCESS, groups={"g-team": [BOB]})
    readers = select(ExternalItemReader.id).order_by(ExternalItemReader.id)
    before = list((await db_session.execute(readers)).scalars())
    await _sync(db_session, tenant, adapter)
    assert list((await db_session.execute(readers)).scalars()) == before
    assert await db_session.scalar(select(func.count(ExternalItemAccess.id))) == 6


async def test_failed_group_read_keeps_members_and_an_empty_group_removes_them(
    db_session: AsyncSession,
) -> None:
    tenant, adapter = await _enforced(
        db_session, 1, access={0: ItemAccess.restricted([TEAM])}, groups={"g-team": [ANN]}
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    adapter.group_error = ConnectorProviderUnavailableError("down")
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {0}
    adapter.group_error = None
    adapter.groups = {"g-team": []}
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == set()
    assert await db_session.scalar(select(func.count(ExternalGroupMember.id))) == 0


async def test_documents_of_a_deleted_connection_stay_closed(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(
        db_session, 2, access={0: ItemAccess.restricted([ANN]), 1: ItemAccess.public()}
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == {0, 1}
    documents = list(await db_session.scalars(select(Document)))
    await ConnectorRepository().delete_connection(db_session, connection_id=tenant.connection_id)
    # What the database does with the link (SQLite tests do not enforce it).
    await db_session.execute(update(Document).values(connector_external_item_id=None))
    for document in documents:
        await db_session.refresh(document)
    access = await source_access_by_document(
        db_session, organization_id=tenant.org_id, documents=documents
    )
    assert set(access) == {str(document.id) for document in documents}
    assert not any(entry.item_ids or entry.granted for entry in access.values())
    # An uploaded document is not bound to any source.
    documents[0].ingestion_source = "upload"
    access = await source_access_by_document(
        db_session, organization_id=tenant.org_id, documents=documents[:1]
    )
    assert access == {}


@pytest.mark.parametrize("failure", ["left out", "error"])
async def test_members_of_a_group_that_stays_unreadable_expire(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    other = AccessPrincipal.group("g-other")
    tenant, adapter = await _enforced(
        db_session,
        2,
        access={0: ItemAccess.restricted([TEAM]), 1: ItemAccess.restricted([other])},
        groups={"g-team": [ANN], "g-other": [ANN]},
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    if failure == "error":
        adapter.group_error = ConnectorProviderUnavailableError("down")
    else:
        adapter.groups = {"g-other": [ANN]}
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {0, 1}

    async def age(provider_id: str) -> None:
        await db_session.execute(
            update(ExternalPrincipal)
            .where(ExternalPrincipal.provider_id == provider_id)
            .values(members_synced_at=datetime.now(UTC) - timedelta(days=8))
        )

    await age("g-team")
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {1}
    # Readable again: the next sync brings the members back.
    adapter.group_error = None
    adapter.groups = {"g-team": [ANN], "g-other": [ANN]}
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {0, 1}


async def test_groups_read_longest_ago_come_first_and_a_short_limit_is_waited_for(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access_module, "_GROUPS_PER_CALL", 1)
    groups = {name: [ANN] for name in ("g-a", "g-b", "g-c")}
    readers = {i: ItemAccess.restricted([AccessPrincipal.group(k)]) for i, k in enumerate(groups)}
    tenant, adapter = await _enforced(db_session, 3, access=readers, groups=groups)
    assert adapter.group_calls == [["g-a"], ["g-b"], ["g-c"]]
    answers: list[Exception | None] = []
    read = adapter.fetch_group_members

    async def limited(**kwargs: Any) -> list[GroupMembers]:
        adapter.group_error = answers.pop(0)
        return await read(**kwargs)

    monkeypatch.setattr(adapter, "fetch_group_members", limited)
    # A short limit is waited for; a long one leaves the rest to the next sync.
    short = ConnectorRateLimitError("wait", retry_after_seconds=1)
    long = ConnectorRateLimitError("wait", retry_after_seconds=3600)
    answers, adapter.group_calls = [short, None, long], []
    await _sync(db_session, tenant, adapter)
    assert adapter.group_calls == [["g-a"], ["g-a"], ["g-b"]]
    answers, adapter.group_calls = [None] * 3, []
    await _sync(db_session, tenant, adapter)
    assert adapter.group_calls == [["g-b"], ["g-c"], ["g-a"]]


async def test_a_run_that_goes_on_asks_only_for_the_groups_that_are_left(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(access_module, "_GROUPS_PER_CALL", 1)
    groups = {name: [ANN] for name in ("g-a", "g-b", "g-c")}
    readers = {i: ItemAccess.restricted([AccessPrincipal.group(k)]) for i, k in enumerate(groups)}
    # The first group cannot be read: it is left out of the answers.
    tenant, adapter = await _enforced(
        db_session, 3, access=readers, groups={"g-b": [ANN], "g-c": [ANN]}
    )
    adapter.group_calls = []
    run_id = await queue_run(_OneSession(db_session), tenant, full=True)
    check, checks = RunContext.check_budget, 0

    def spent(self: RunContext) -> None:
        nonlocal checks
        if adapter.group_calls:
            checks += 1
            if checks == 2:
                raise BudgetSpentError
        check(self)

    monkeypatch.setattr(RunContext, "check_budget", spent)
    for status in ("running", "completed"):
        result = await make_engine(adapter, with_bridge=True).run_sync(
            db_session, sync_run_id=run_id, organization_id=tenant.org_id
        )
        assert result.status == status
    assert adapter.group_calls == [["g-a"], ["g-b"], ["g-c"]]


@pytest.mark.parametrize("failure", ["content", "groups", "sign-in"])
async def test_a_run_that_fails_still_checks_the_groups(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    other = AccessPrincipal.group("g-other")
    tenant, adapter = await _enforced(
        db_session,
        2,
        access={0: ItemAccess.restricted([TEAM]), 1: ItemAccess.restricted([other])},
        groups={"g-team": [ANN], "g-other": [ANN]},
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    adapter.groups = {"g-team": [ANN], "g-other": []}
    error = ConnectorAuthError if failure == "sign-in" else ConnectorContentError

    async def refused(*args: Any, **kwargs: Any) -> Any:
        raise error("one source is gone")

    monkeypatch.setattr(adapter, "list_items", refused)
    monkeypatch.setattr(adapter, "delta_sync", refused)
    if failure == "groups":
        monkeypatch.setattr(SyncAccessWriter, "refresh_groups", refused)
    await db_session.execute(
        update(ExternalPrincipal)
        .where(ExternalPrincipal.provider_id == "g-team")
        .values(members_synced_at=datetime.now(UTC) - timedelta(days=8))
    )
    await _sync(db_session, tenant, adapter, "failed")
    # Read again, or, when that is not possible, only the group that was not read for long ends.
    assert await _visible(db_session, tenant, ann) == ({0} if failure == "content" else {1})


async def test_a_failed_run_that_lost_its_lease_leaves_the_groups_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = SyncAccessWriter(SimpleNamespace())  # type: ignore[arg-type]
    monkeypatch.setattr(writer, "refresh_groups", AsyncMock(side_effect=LeaseLostError("run")))
    monkeypatch.setattr(writer, "_expire_groups", expire := AsyncMock())
    with pytest.raises(LeaseLostError):
        await writer.after_failure(SimpleNamespace(), SimpleNamespace(), signed_in=True)  # type: ignore[arg-type]
    expire.assert_not_called()


@both
async def test_an_address_belongs_to_one_person(db_session: AsyncSession) -> None:
    tenant, adapter = await _enforced(db_session, 2, access={0: ItemAccess.restricted([ANN])})
    ann = await _member(db_session, tenant, "ann@example.test")
    # Without an address in the answer the known one stays.
    adapter.access = {0: ItemAccess.restricted([AccessPrincipal.user("u-ann")])}
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {0}
    # The address now belongs to somebody else, who must not get the old person's page.
    adapter.access[1] = ItemAccess.restricted([AccessPrincipal.user("u-new", ANN.email)])
    await _sync(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == {1}


async def test_a_repeated_person_keeps_the_first_address(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    bare = AccessPrincipal.user("u-ann")
    ids = await ItemAccessRepository().save_principals(
        db_session,
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        principals=[bare, ANN, bare],
    )
    assert len(ids) == 1
    emails = await db_session.scalars(select(ExternalPrincipal.email))
    assert list(emails) == ["ann@example.test"]


async def test_same_content_in_two_places_is_open_to_readers_of_either(
    db_session: AsyncSession,
) -> None:
    tenant, _ = await _enforced(db_session, 2, access={0: ItemAccess.restricted([ANN])})
    ann = await _member(db_session, tenant, "ann@example.test")
    documents = await _documents(db_session, tenant)
    second = documents[item_id(1)]
    copy = documents[item_id(0)].connector_external_item_id
    db_session.add(
        SourceDocument(
            organization_id=tenant.org_id,
            external_item_id=copy,
            document_id=second.id,
            content_hash="a" * 64,
            sync_version=1,
        )
    )
    await db_session.flush()
    assert await _visible(db_session, tenant, ann) == {0, 1}
    # A deleted copy gives nothing; the document's own item decides again.
    await db_session.execute(
        update(ExternalItem).where(ExternalItem.id == copy).values(deleted_at=func.now())
    )
    assert await _visible(db_session, tenant, ann) == {0}


async def test_other_organizations_and_inactive_people_get_nothing(
    db_session: AsyncSession,
) -> None:
    tenant, _ = await _enforced(db_session, 1, access={0: ItemAccess.public()})
    other = await seed_tenant(db_session)
    ann = await _member(db_session, tenant, "ann@example.test")
    stranger = await _member(db_session, other, "stranger@example.test")
    items = {(await _documents(db_session, tenant))[item_id(0)].connector_external_item_id}
    call = {"organization_id": tenant.org_id, "item_ids": items}
    assert await readable_item_ids(db_session, user_id=UUID(ann.user_id), **call) == items
    assert await readable_item_ids(db_session, user_id=UUID(stranger.user_id), **call) == set()
    assert (
        await readable_item_ids(
            db_session,
            user_id=UUID(stranger.user_id),
            organization_id=other.org_id,
            item_ids=items,
        )
        == set()
    )
    await db_session.execute(
        update(User).where(User.id == UUID(ann.user_id)).values(is_active=False)
    )
    assert await readable_item_ids(db_session, user_id=UUID(ann.user_id), **call) == set()
    call["item_ids"] = set()
    assert await readable_item_ids(db_session, user_id=UUID(ann.user_id), **call) == set()


async def test_single_document_citations_and_service_accounts(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 1, access={0: ItemAccess.restricted([ANN])})
    ann = await _member(db_session, tenant, "ann@example.test")
    eve = await _member(db_session, tenant, "eve@example.test")
    document = (await _documents(db_session, tenant))[item_id(0)]
    context = {
        "document": document,
        "organization_id": tenant.org_id,
        "subject_accessible_collection_ids": [],
    }

    async def decide(principal: AuthenticatedPrincipal) -> Any:
        resource = await build_document_resource_context(db_session, **context)
        return await AuthorizationService().authorize(principal, Action.view, resource, db_session)

    assert (await decide(ann)).result == "allow"
    denied = await decide(eve)
    assert (denied.matched_rule, denied.deny_reason) == (
        "source_access",
        DenyReason.connector_acl_denied,
    )
    service = AuthenticatedPrincipal(
        user_id="svc:reader",
        organization_id=str(tenant.org_id),
        roles=["member"],
        auth_provider="app",
    )
    assert (await decide(service)).matched_rule == "source_access"

    @dataclass
    class Chunk:
        document_id: UUID

    for principal, expected in ((ann, 1), (eve, 0)):
        kept = await filter_chunks_by_cite_access(
            db_session,
            principal=principal,
            organization_id=tenant.org_id,
            user_id=UUID(principal.user_id),
            user_roles=["member"],
            chunks=[Chunk(document.id)],
        )
        assert len(kept) == expected


def test_engine_stays_closed_when_nobody_resolved_access() -> None:
    subject = SubjectContext(
        user_id="u",
        organization_id="o",
        roles=frozenset({"member"}),
        resolved_permissions=frozenset({"documents:view"}),
    )
    resource = ResourceContext(
        resource_type=ResourceType.document,
        resource_id="d",
        organization_id="o",
        source_access=SourceAccess(item_ids=frozenset({"i"})),
    )
    assert PolicyEngine().authorize(subject, Action.view, resource).result == "deny"


async def test_uploaded_documents_are_not_bound(db_session: AsyncSession) -> None:
    @dataclass
    class Upload:
        id: UUID
        connector_external_item_id: UUID | None = None
        ingestion_source: str = "upload"

    bound = await source_access_by_document(
        db_session, organization_id=uuid4(), documents=[Upload(uuid4())]
    )
    assert bound == {}


async def test_delta_page_stores_access(db_session: AsyncSession) -> None:
    tenant, adapter = await _enforced(db_session, 1, access={0: ItemAccess.restricted([ANN])})
    adapter.access[0] = ItemAccess.restricted([BOB])
    item = adapter.make_item(0)
    adapter.delta_sync = AsyncMock(  # type: ignore[method-assign]
        return_value=DeltaPage(
            items=[DeltaItem(item.provider_item_id, item=item)], next_cursor={"since": "2"}
        )
    )
    run_id = await queue_run(_OneSession(db_session), tenant)
    from app.models.connector_sync import ConnectorSyncRun

    await db_session.execute(
        update(ConnectorSyncRun)
        .where(ConnectorSyncRun.id == run_id)
        .values(cursor_before_json={"since": "1"})
    )
    await make_engine(adapter, with_bridge=True).run_sync(
        db_session, sync_run_id=run_id, organization_id=tenant.org_id
    )
    adapter.delta_sync.assert_awaited_once()
    bob = await _member(db_session, tenant, "bob@example.test")
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, bob) == {0}
    assert await _visible(db_session, tenant, ann) == set()


async def test_link_to_the_source_follows_the_policy(db_session: AsyncSession) -> None:
    tenant, _ = await _enforced(db_session, 1, access={0: ItemAccess.public()})
    lookup = DocumentLookupRepository().has_user_source_acl_allow
    call = {"user_id": tenant.user_id, "connection_id": tenant.connection_id}
    assert await lookup(db_session, organization_id=tenant.org_id, **call)
    assert not await lookup(db_session, organization_id=uuid4(), **call)
    await _set_policy(db_session, tenant, "record_only")
    assert not await lookup(db_session, organization_id=tenant.org_id, **call)


# --- API ---------------------------------------------------------------------------------------


@both
async def test_report_and_policy_over_http(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, foreign_headers = await seed_principal(db_session, OrganizationRole.admin)
    tenant = await seed_tenant(db_session)
    await _sync(
        db_session, tenant, _adapter(tenant, 6, access=ACCESS, groups={"g-team": [BOB, ANN]})
    )
    ann = await _member(db_session, tenant, "ann@example.test")
    await _member(db_session, tenant, "eve@example.test")
    org = await db_session.get_one(Organization, tenant.org_id)
    _, headers = await seed_user(db_session, org, OrganizationRole.admin)

    url = f"/api/v1/connectors/{tenant.connection_id}/source-access"
    # An admin of another organization cannot tell that the connection exists.
    assert (await cov_client.get(url, headers=foreign_headers)).status_code == 404
    answer = await cov_client.put(url, headers=foreign_headers, json={"policy": "open"})
    assert answer.status_code == 404

    response = await cov_client.get(url, headers=headers, params={"limit": 1})
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["policy"] == "record_only"
    assert report["documents"] == 6
    assert report["documents_by_mode"] == {"public_in_source": 1, "restricted": 3, "unknown": 2}
    assert (report["people"], report["people_matched"]) == (2, 1)
    assert (report["groups"], report["groups_never_read"]) == (1, 0)
    assert report["oldest_group_read_at"]
    assert report["members_total"] == 2
    assert [(m["user_id"], m["readable_documents"]) for m in report["members"]] == [
        (ann.user_id, 3)
    ]

    for _ in range(2):
        answer = await cov_client.put(url, headers=headers, json={"policy": "enforced"})
        assert answer.json() == {
            "connection_id": str(tenant.connection_id),
            "policy": "enforced",
        }
    audits = await db_session.execute(
        select(AuditLog.metadata_json).where(
            AuditLog.organization_id == tenant.org_id,
            AuditLog.action == "connector.source.permission_changed",
        )
    )
    assert [row["policy"] for row in audits.scalars()] == ["enforced"]
    assert (await cov_client.put(url, headers=headers, json={"policy": "x"})).status_code == 422


async def test_source_access_needs_an_admin(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.member)
    url = f"/api/v1/connectors/{uuid4()}/source-access"
    assert (await cov_client.get(url, headers=headers)).status_code == 403
    assert (await cov_client.put(url, headers=headers, json={"policy": "open"})).status_code == 403


async def test_private_source_is_closed_even_in_log_only_mode(
    cov_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "feature_enable_authorization_enforcement", False)
    user, org, headers = await seed_principal(db_session, OrganizationRole.member)
    tenant, _ = await _enforced(db_session, 1)
    document = (await _documents(db_session, tenant))[item_id(0)]
    # Put the caller's organization on the synced rows.
    for model, key in (
        (ConnectorConnection, ConnectorConnection.id == tenant.connection_id),
        (ExternalItem, ExternalItem.connection_id == tenant.connection_id),
        (SourceDocument, SourceDocument.document_id == document.id),
        (ExternalItemAccess, ExternalItemAccess.connection_id == tenant.connection_id),
        (Document, Document.id == document.id),
    ):
        await db_session.execute(update(model).where(key).values(organization_id=org.id))
    url = f"/api/v1/documents/{document.id}"
    assert (await cov_client.get(url, headers=headers)).status_code == 404
    await _set_policy(db_session, tenant, "open")
    assert (await cov_client.get(url, headers=headers)).status_code == 200
    assert user.id and await db_session.scalar(select(func.count(ExternalPrincipal.id))) == 0
