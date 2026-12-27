"""What stops or ends a link: errors of the provider, changes meanwhile, a disconnect."""

from tests.cov_http3_support import seed_principal, seed_user

# isort: split
import asyncio
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.testing import capture_logs

from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services import account_link_sign_in
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.interfaces.http import connector_access
from app.interfaces.http import connector_account_links as http
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import (
    ExternalGroupMember,
    ExternalItemAccess,
    ExternalItemReader,
    ExternalPrincipal,
)
from app.models.connector_account_link import ConnectorAccountLink
from app.models.connector_sync import ConnectorSyncJob
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.user import User
from tests.account_link_support import (
    BASE,
    MEMBER_TOKEN,
    Demo,
    audits,
    code_of,
    database_text,
    finish,
    link,
    start,
    stored_links,
)

pytest_plugins = ["tests.cov_http3_support", "tests.account_link_support"]
member_role = OrganizationRole.member


# --- what can go wrong at the provider ---------------------------------------------------------


def _status(status: int, **body: Any) -> Any:
    return lambda _: httpx.Response(status, json=body)


@pytest.mark.parametrize(
    ("change", "code", "expected", "given_back"),
    [
        ({}, None, (400, "sign_in_cancelled"), False),
        ({}, "", (400, "sign_in_cancelled"), False),
        (
            {"token_answer": _status(400, error="invalid_grant")},
            "c",
            (400, "sign_in_failed"),
            False,
        ),
        ({"token_answer": _status(503)}, "c", (502, "source_unavailable"), False),
        ({"has_token_client": False}, "c", (400, "sign_in_failed"), False),
        ({"account": None}, "c", (409, "account_not_usable"), True),
        ({"account": "x" * 256}, "c", (409, "account_not_usable"), True),
        ({"error": ConnectorPermissionError("no")}, "c", (409, "account_not_usable"), True),
        ({"error": KeyError(MEMBER_TOKEN)}, "c", (409, "account_not_usable"), True),
        (
            {"error": ConnectorProviderUnavailableError("down")},
            "c",
            (502, "source_unavailable"),
            True,
        ),
        (
            {"error": ConnectorRateLimitError("slow", retry_after_seconds=7)},
            "c",
            (429, "source_busy"),
            True,
        ),
    ],
)
async def test_provider_errors_link_nothing(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    demo: Demo,
    change: dict[str, Any],
    code: str | None,
    expected: tuple[int, str],
    given_back: bool,
) -> None:
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    for name, value in change.items():
        setattr(demo.adapter if name in ("account", "error") else demo, name, value)
    state = await start(cov_client, headers, connection.id)
    with capture_logs() as events:
        answer = await finish(cov_client, headers, state, code)
    assert code_of(answer) == expected
    assert answer.headers.get("retry-after") == ("7" if expected[0] == 429 else None)
    assert bool(demo.forms("/revoke")) is given_back
    assert MEMBER_TOKEN not in f"{events}{answer.text}{await database_text(db_session)}"
    assert await stored_links(db_session) == []
    assert await audits(db_session) == [
        ("connector.account.link_failed", {"provider_key": "demo", "reason": expected[1]})
    ]


async def test_a_token_that_cannot_be_given_back_is_forgotten(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    demo.revoke_status = 503
    assert (await link(cov_client, headers, connection.id)).status_code == 200

    async def never(**_: Any) -> None:
        await asyncio.sleep(60)

    service = demo.service()
    monkeypatch.setattr(service.lifecycle, "revoke_tokens", never)
    monkeypatch.setattr(account_link_sign_in, "_REVOKE_SECONDS", 0.01)
    monkeypatch.setattr(http, "_links", lambda: service)
    await cov_client.delete(f"{BASE}/{connection.id}/account-link", headers=headers)
    with capture_logs() as events:
        assert (await link(cov_client, headers, connection.id)).status_code == 200
    [event] = [e for e in events if e["event"] == "connector.account_link.token_not_given_back"]
    assert event["error"] == "CallTimeoutError"


# --- things that change during the sign-in -----------------------------------------------------


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("left", (400, "invalid_state")),
        ("deactivated", (400, "invalid_state")),
        ("other_host", (400, "invalid_state")),
        ("disconnected", (409, "not_offered")),
        ("deleted", (404, "connection_not_found")),
    ],
)
async def test_changes_during_the_sign_in_win(
    cov_client: AsyncClient,
    db_session: AsyncSession,
    demo: Demo,
    monkeypatch: pytest.MonkeyPatch,
    case: str,
    expected: tuple[int, str],
) -> None:
    _, org, _ = await seed_principal(db_session)
    ann, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    state = await start(cov_client, headers, connection.id)

    async def meanwhile(**_: Any) -> str:
        if case == "left":
            await db_session.execute(
                delete(OrganizationMember).where(OrganizationMember.user_id == ann.id)
            )
        elif case == "deactivated":
            await db_session.execute(update(User).where(User.id == ann.id).values(is_active=False))
        elif case == "other_host":
            await demo.sign_in(db_session, connection, host="other")
        elif case == "disconnected":
            await db_session.execute(update(ConnectorConnection).values(status="revoked"))
        else:
            await db_session.execute(delete(ConnectorConnection))
            db_session.expunge(connection)
        await db_session.commit()
        return "u-ann"

    monkeypatch.setattr(demo.adapter, "read_own_account", meanwhile)
    assert code_of(await finish(cov_client, headers, state)) == expected
    assert await stored_links(db_session) == []


# --- the end of a link -------------------------------------------------------------------------


async def test_disconnecting_removes_the_links(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo
) -> None:
    admin, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=admin.id)
    other = await demo.connect(db_session, organization_id=org.id, name="Other")
    for target in (connection, other):
        assert (await link(cov_client, headers, target.id)).status_code == 200
    await demo.lifecycle.disconnect(
        db_session, organization_id=org.id, connection_id=connection.id, user_id=admin.id
    )
    left = (await db_session.scalars(select(ConnectorAccountLink.connection_id))).all()
    assert list(left) == [other.id]


async def _readable_item(session: AsyncSession, connection: ConnectorConnection) -> UUID:
    """An item for one person and one group, and a schedule."""
    mine: dict[str, Any] = {
        "organization_id": connection.organization_id,
        "connection_id": connection.id,
    }
    item = ExternalItem(
        **mine,
        provider_item_id="1",
        item_type="record",
        title="One",
        source_url="https://acme.demo.test/1",
        content_hash="0" * 64,
        source_updated_at=datetime.now(UTC),
    )
    session.add_all([item, ConnectorSyncJob(**mine, name="Every day")])
    await session.flush()
    readers = [AccessPrincipal.user("u-ann"), AccessPrincipal.group("g")]
    repository = ItemAccessRepository()
    ids = await repository.save_principals(session, **mine, principals=readers)
    person, group = ids[("user", "u-ann")], ids[("group", "g")]
    org = {"organization_id": connection.organization_id}
    session.add_all(
        [
            ExternalGroupMember(**org, group_id=group, member_id=person),
            ExternalItemReader(**org, external_item_id=item.id, principal_id=person),
            ExternalItemAccess(
                **mine,
                external_item_id=item.id,
                mode="restricted",
                access_hash=ItemAccess.restricted(readers).digest(),
            ),
        ]
    )
    await session.commit()
    return item.id


@pytest.mark.parametrize(("host", "links"), [("acme", 1), ("other", 0)])
async def test_signing_in_to_another_workspace_removes_the_links(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, host: str, links: int
) -> None:
    admin, org, _ = await seed_principal(db_session)
    _, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id, user_id=admin.id)
    assert (await link(cov_client, headers, connection.id)).status_code == 200
    item_id = await _readable_item(db_session, connection)
    started = await demo.lifecycle.begin_connect(
        db_session,
        organization_id=org.id,
        provider_key="demo",
        redirect_uri="https://api.example.test/callback",
        user_id=admin.id,
        connection_id=connection.id,
        config={"host": host},
    )
    demo.token_answer = _status(200, access_token="new", scope="read")
    await demo.lifecycle.complete_callback_public(db_session, state=started.state, code="c")
    assert len(await stored_links(db_session)) == links
    removed = [m for action, m in await audits(db_session) if action.endswith("links_removed")]
    assert removed == ([] if links else [{"provider_key": "demo", "links": 1}])
    # Items of the earlier workspace stay closed until a full pass has read their access.
    for model in (ExternalPrincipal, ExternalGroupMember, ExternalItemReader):
        assert bool(await db_session.scalar(select(func.count(model.id)))) is bool(links)
    access = await db_session.scalar(
        select(ExternalItemAccess).where(ExternalItemAccess.external_item_id == item_id)
    )
    assert access is not None
    assert access.mode == ("restricted" if links else "unknown")
    assert (access.access_hash == ItemAccess.unknown().digest()) is not bool(links)
    full = await db_session.scalar(select(ConnectorSyncJob.last_full_run_at))
    assert (full is not None) is not bool(links)


async def test_the_report_counts_the_people_who_linked(
    cov_client: AsyncClient, db_session: AsyncSession, demo: Demo, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, org, admin = await seed_principal(db_session)
    ann, headers = await seed_user(db_session, org, member_role)
    connection = await demo.connect(db_session, organization_id=org.id)
    for provider_id in ("u-ann", "u-bob"):
        db_session.add(
            ExternalPrincipal(
                organization_id=org.id,
                connection_id=connection.id,
                kind="user",
                provider_id=provider_id,
            )
        )
    await db_session.commit()
    url = f"{BASE}/{connection.id}/source-access"
    report = (await cov_client.get(url, headers=admin)).json()
    assert (report["people_linked"], report["people_matched"]) == (0, 0)
    assert report["offers_links"] is False
    monkeypatch.setattr(connector_access._service, "provider_registry", demo.registry)
    assert (await cov_client.get(url, headers=admin)).json()["offers_links"] is True
    assert (await link(cov_client, headers, connection.id)).status_code == 200
    report = (await cov_client.get(url, headers=admin)).json()
    assert (report["people_linked"], report["people_matched"], report["people"]) == (1, 1, 2)
    assert (await cov_client.get(url, headers=headers)).status_code == 403
    assert await db_session.scalar(select(func.count(User.id)).where(User.id == ann.id)) == 1
