"""Channel scopes and allowed scope modes for collaboration bots (R09-04, v090-C1)."""

from uuid import uuid4

import pytest
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.token_codec import create_app_access_token
from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.domains.bots.schemas.bots import BotInstallationConfig
from app.domains.bots.services.channel_scopes import (
    carry_typed_keys,
    merge_installation_config,
    parse_installation_config,
)
from app.models.bot import BotInstallation
from app.models.collection import Collection, CollectionDocument
from app.models.organization import Organization
from app.models.usage import AuditLog
from app.models.user import User
from tests.test_bots_api import (
    FakeAsyncHttpClient,
    FakeQdrantClient,
    FakeQdrantResult,
    _auth_headers,
    _inject_providers,
    _seed_document_with_chunk,
    _seed_installation_and_mapping,
    _seed_org_user,
    _sync_bot_headers,
    bot_client,  # noqa: F401
)

_ANSWER = (
    '{"answer":"Employees receive twenty days of annual leave.","not_found":false,"citations":[]}'
)


def _admin_token(admin: User, org: Organization) -> str:
    return create_app_access_token(
        subject=admin.external_auth_id,
        organization_id=str(org.id),
        expires_in_seconds=600,
    )


async def _collection(
    db_session: AsyncSession,
    *,
    org: Organization,
    owner: User,
    name: str,
    document_ids: list[object],
    access_policy: str = "org_wide",
) -> Collection:
    collection = Collection(
        organization_id=org.id, owner_id=owner.id, name=name, access_policy=access_policy
    )
    db_session.add(collection)
    await db_session.flush()
    for document_id in document_ids:
        db_session.add(CollectionDocument(collection_id=collection.id, document_id=document_id))
    await db_session.commit()
    return collection


def _slack_event(text: str, *, channel: str = "C-HR") -> dict[str, object]:
    return {
        "type": "event_callback",
        "team_id": "T-BOT",
        "event": {"type": "app_mention", "user": "U-BOT", "channel": channel, "text": text},
    }


def _qdrant_hits(org: Organization, *pairs: tuple[object, object, str]) -> None:
    qdrant_module.qdrant_client = FakeQdrantClient(
        [
            FakeQdrantResult(
                score=0.99 - index * 0.01,
                payload={
                    "organization_id": str(org.id),
                    "document_id": str(document.id),  # type: ignore[attr-defined]
                    "chunk_id": str(chunk.id),  # type: ignore[attr-defined]
                    "filename": filename,
                    "page_number": 1,
                    "text": "Employees receive twenty days of annual leave.",
                },
            )
            for index, (document, chunk, filename) in enumerate(pairs)
        ]
    )


async def _put_scopes(
    client: AsyncClient, *, token: str, org: Organization, installation_id: object, body: dict
) -> object:
    return await client.put(
        f"/api/v1/admin/bots/installations/{installation_id}/channel-scopes",
        headers=_auth_headers(token=token, organization_id=str(org.id)),
        json=body,
    )


def test_config_schema_validation_rules() -> None:
    config = BotInstallationConfig()
    assert config.allowed_scope_modes == ["all", "collection", "documents", "none"]
    assert config.require_channel_mapping is False
    doc = str(uuid4())
    with pytest.raises(ValueError):
        BotInstallationConfig.model_validate(
            {"channel_scopes": [{"channel_id": "C1", "document_ids": [doc]}] * 2}
        )
    with pytest.raises(ValueError):
        BotInstallationConfig.model_validate({"channel_scopes": [{"channel_id": "C1"}]})
    with pytest.raises(ValueError):
        BotInstallationConfig.model_validate({"allowed_scope_modes": ["everything"]})
    with pytest.raises(ValueError):
        BotInstallationConfig.model_validate(
            {"channel_scopes": [{"channel_id": "C1", "collection_ids": [str(uuid4())] * 51}]}
        )
    with pytest.raises(ValueError):
        BotInstallationConfig.model_validate(
            {"channel_scopes": [{"channel_id": " ", "document_ids": [doc]}]}
        )
    parsed = BotInstallationConfig.model_validate(
        {
            "allowed_scope_modes": ["documents", "all", "all"],
            "channel_scopes": [
                {"channel_id": " C1 ", "document_ids": [doc, doc], "label": "  "},
            ],
        }
    )
    assert parsed.allowed_scope_modes == ["all", "documents"]
    assert parsed.channel_scopes[0].channel_id == "C1"
    assert parsed.channel_scopes[0].document_ids == [parsed.channel_scopes[0].document_ids[0]]
    assert parsed.channel_scopes[0].label is None
    assert parsed.scope_for_channel(None) is None
    assert parsed.scope_for_channel("C2") is None


def test_config_helpers_keep_free_form_keys_and_fall_back_on_invalid() -> None:
    raw = {"greeting": "hi", "channel_scopes": [{"channel_id": "C1"}]}
    assert parse_installation_config(raw) == BotInstallationConfig()
    assert parse_installation_config(None) == BotInstallationConfig()
    merged = merge_installation_config({"greeting": "hi"}, BotInstallationConfig())
    assert merged["greeting"] == "hi"
    assert merged["require_channel_mapping"] is False
    carried = carry_typed_keys({"require_channel_mapping": True, "old": 1}, {"new": 2})
    assert carried == {"new": 2, "require_channel_mapping": True}


@pytest.mark.asyncio
async def test_put_and_get_channel_scopes_round_trip(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    document, _ = await _seed_document_with_chunk(
        db_session, organization=org, uploader=member, filename="a.pdf", text="Leave policy."
    )
    collection = await _collection(
        db_session, org=org, owner=member, name="HR", document_ids=[document.id]
    )
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    installation.config_json = {"greeting": "hello"}
    await db_session.commit()
    token = _admin_token(admin, org)

    response = await _put_scopes(
        bot_client,
        token=token,
        org=org,
        installation_id=installation.id,
        body={
            "channel_scopes": [
                {
                    "channel_id": "C-HR",
                    "collection_ids": [str(collection.id)],
                    "document_ids": [str(document.id)],
                    "label": "HR channel",
                }
            ],
            "allowed_scope_modes": ["collection", "documents"],
            "require_channel_mapping": True,
        },
    )
    assert response.status_code == 200, response.text
    config = response.json()["config"]
    assert config["channel_scopes"][0]["label"] == "HR channel"
    assert config["allowed_scope_modes"] == ["collection", "documents"]

    fetched = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/channel-scopes",
        headers=_auth_headers(token=token, organization_id=str(org.id)),
    )
    assert fetched.status_code == 200
    assert fetched.json()["config"] == config

    refreshed = await db_session.get(BotInstallation, installation.id)
    assert refreshed is not None
    await db_session.refresh(refreshed)
    assert refreshed.config_json["greeting"] == "hello"

    # A generic PATCH of the free-form config keeps the typed keys.
    patched = await bot_client.patch(
        f"/api/v1/admin/bots/installations/{installation.id}",
        headers=_auth_headers(token=token, organization_id=str(org.id)),
        json={"config": {"greeting": "hi again"}},
    )
    assert patched.status_code == 200
    assert patched.json()["config"]["require_channel_mapping"] is True
    assert patched.json()["config"]["greeting"] == "hi again"

    actions = {row.action for row in (await db_session.execute(select(AuditLog))).scalars()}
    assert "bots.channel_scopes.updated" in actions


@pytest.mark.asyncio
async def test_channel_scopes_reject_cross_org_targets(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    other_org, _, other_member = await _seed_org_user(db_session)
    other_document, _ = await _seed_document_with_chunk(
        db_session, organization=other_org, uploader=other_member, filename="x.pdf", text="x"
    )
    other_collection = await _collection(
        db_session, org=other_org, owner=other_member, name="Other", document_ids=[]
    )
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    token = _admin_token(admin, org)

    bad_collection = await _put_scopes(
        bot_client,
        token=token,
        org=org,
        installation_id=installation.id,
        body={
            "channel_scopes": [{"channel_id": "C1", "collection_ids": [str(other_collection.id)]}]
        },
    )
    assert bad_collection.status_code == 422
    assert bad_collection.json()["detail"]["code"] == "unknown_collection"

    bad_document = await _put_scopes(
        bot_client,
        token=token,
        org=org,
        installation_id=installation.id,
        body={"channel_scopes": [{"channel_id": "C1", "document_ids": [str(other_document.id)]}]},
    )
    assert bad_document.status_code == 422
    assert bad_document.json()["detail"]["code"] == "unknown_document"

    via_patch = await bot_client.patch(
        f"/api/v1/admin/bots/installations/{installation.id}",
        headers=_auth_headers(token=token, organization_id=str(org.id)),
        json={
            "config": {
                "channel_scopes": [{"channel_id": "C1", "document_ids": [str(other_document.id)]}]
            }
        },
    )
    assert via_patch.status_code == 422
    assert via_patch.json()["detail"]["code"] == "unknown_document"

    malformed = await _put_scopes(
        bot_client,
        token=token,
        org=org,
        installation_id=installation.id,
        body={"channel_scopes": [{"channel_id": "C1"}]},
    )
    assert malformed.status_code == 422

    invalid_patch = await bot_client.patch(
        f"/api/v1/admin/bots/installations/{installation.id}",
        headers=_auth_headers(token=token, organization_id=str(org.id)),
        json={"config": {"allowed_scope_modes": ["everything"]}},
    )
    assert invalid_patch.status_code == 422

    # The other organisation's admin cannot read this installation's scopes.
    other_admin_token = _admin_token(member, other_org)
    cross = await bot_client.get(
        f"/api/v1/admin/bots/installations/{installation.id}/channel-scopes",
        headers=_auth_headers(token=other_admin_token, organization_id=str(other_org.id)),
    )
    assert cross.status_code in {403, 404}


@pytest.mark.asyncio
async def test_member_cannot_manage_channel_scopes(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    org, _, member = await _seed_org_user(db_session)
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    token = _admin_token(member, org)
    response = await _put_scopes(
        bot_client, token=token, org=org, installation_id=installation.id, body={}
    )
    assert response.status_code == 403


async def _mapped_setup(
    db_session: AsyncSession,
) -> tuple[Organization, User, BotInstallation, dict[str, object]]:
    org, admin, member = await _seed_org_user(db_session)
    hr_doc, hr_chunk = await _seed_document_with_chunk(
        db_session, organization=org, uploader=member, filename="hr.pdf", text="Leave policy."
    )
    finance_doc, finance_chunk = await _seed_document_with_chunk(
        db_session, organization=org, uploader=member, filename="fin.pdf", text="Budget."
    )
    hr = await _collection(db_session, org=org, owner=member, name="HR", document_ids=[hr_doc.id])
    finance = await _collection(
        db_session, org=org, owner=member, name="Finance", document_ids=[finance_doc.id]
    )
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    installation.config_json = {
        "channel_scopes": [{"channel_id": "C-HR", "collection_ids": [str(hr.id)]}],
    }
    await db_session.commit()
    return (
        org,
        admin,
        installation,
        {
            "hr": hr,
            "finance": finance,
            "hr_doc": hr_doc,
            "hr_chunk": hr_chunk,
            "finance_doc": finance_doc,
            "finance_chunk": finance_chunk,
        },
    )


@pytest.mark.asyncio
async def test_mapped_channel_uses_mapping_and_only_narrows(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, _, seeded = await _mapped_setup(db_session)
    _qdrant_hits(
        org,
        (seeded["finance_doc"], seeded["finance_chunk"], "fin.pdf"),
        (seeded["hr_doc"], seeded["hr_chunk"], "hr.pdf"),
    )
    _inject_providers(monkeypatch, answer=_ANSWER)

    default = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?"),
    )
    assert default.status_code == 200
    body = default.json()
    assert body["ok"] is True, body
    cited = {citation["document_id"] for citation in body["citations"]}
    assert cited == {str(seeded["hr_doc"].id)}  # type: ignore[attr-defined]

    wider = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Budget? --collection {seeded['finance'].id}"),  # type: ignore[attr-defined]
    )
    assert wider.json()["ok"] is False
    assert wider.json()["error"]["code"] == "scope_not_allowed"

    outside_doc = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Budget? --document {seeded['finance_doc'].id}"),  # type: ignore[attr-defined]
    )
    assert outside_doc.json()["error"]["code"] == "scope_not_allowed"

    garbage_doc = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("Budget? --document not-a-uuid"),
    )
    assert garbage_doc.json()["error"]["code"] == "scope_not_allowed"

    inside_doc = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Leave? --document {seeded['hr_doc'].id}"),  # type: ignore[attr-defined]
    )
    assert inside_doc.json()["ok"] is True, inside_doc.json()

    narrower = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Leave? --collection {seeded['hr'].id}"),  # type: ignore[attr-defined]
    )
    assert narrower.json()["ok"] is True

    rejected = [
        row
        for row in (await db_session.execute(select(AuditLog))).scalars()
        if row.action == "bots.ask.rejected_scope"
    ]
    assert {row.metadata_json["error_code"] for row in rejected} == {"scope_not_allowed"}


@pytest.mark.asyncio
async def test_connector_scope_on_mapped_channel_is_refused(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    await _mapped_setup(db_session)
    response = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json={
            **_slack_event("Anything?"),
            "source_scope": {"mode": "uploaded"},
        },
    )
    assert response.json()["error"]["code"] == "scope_not_allowed"


@pytest.mark.asyncio
async def test_require_channel_mapping_refuses_unmapped_channel(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
) -> None:
    _, _, installation, _ = await _mapped_setup(db_session)
    installation.config_json = {**installation.config_json, "require_channel_mapping": True}
    await db_session.commit()
    response = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?", channel="C-RANDOM"),
    )
    assert response.json()["ok"] is False
    assert response.json()["error"]["code"] == "channel_not_mapped"


@pytest.mark.asyncio
async def test_allowed_scope_modes_gate_unmapped_asks(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, installation, seeded = await _mapped_setup(db_session)
    installation.config_json = {**installation.config_json, "allowed_scope_modes": ["collection"]}
    await db_session.commit()
    _qdrant_hits(org, (seeded["hr_doc"], seeded["hr_chunk"], "hr.pdf"))
    _inject_providers(monkeypatch, answer=_ANSWER)

    unscoped = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?", channel="C-OPEN"),
    )
    assert unscoped.json()["error"]["code"] == "scope_mode_not_allowed"

    scoped = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Leave? --collection {seeded['hr'].id}", channel="C-OPEN"),  # type: ignore[attr-defined]
    )
    assert scoped.json()["ok"] is True, scoped.json()


@pytest.mark.asyncio
async def test_mapping_never_widens_access_beyond_the_mapped_user(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, admin, member = await _seed_org_user(db_session)
    allowed_doc, allowed_chunk = await _seed_document_with_chunk(
        db_session, organization=org, uploader=member, filename="leave.pdf", text="Leave."
    )
    secret_doc, secret_chunk = await _seed_document_with_chunk(
        db_session, organization=org, uploader=admin, filename="board.pdf", text="Secret."
    )
    await _collection(
        db_session,
        org=org,
        owner=admin,
        name="Board",
        document_ids=[secret_doc.id],
        access_policy="admin_only",
    )
    installation = await _seed_installation_and_mapping(db_session, organization=org, user=member)
    installation.config_json = {
        "channel_scopes": [
            {"channel_id": "C-HR", "document_ids": [str(allowed_doc.id), str(secret_doc.id)]}
        ]
    }
    await db_session.commit()
    _qdrant_hits(
        org,
        (secret_doc, secret_chunk, "board.pdf"),
        (allowed_doc, allowed_chunk, "leave.pdf"),
    )
    _inject_providers(monkeypatch, answer=_ANSWER)

    response = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?"),
    )
    body = response.json()
    cited = {citation["document_id"] for citation in body.get("citations", [])}
    assert str(secret_doc.id) not in cited
    assert "board.pdf" not in response.text
    assert body["ok"] is True, body
    assert cited == {str(allowed_doc.id)}


@pytest.mark.asyncio
async def test_typed_document_ids_keep_the_chat_cap_but_a_mapping_may_exceed_it(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, _, installation, seeded = await _mapped_setup(db_session)
    member = await db_session.get(User, seeded["hr_doc"].uploaded_by_user_id)  # type: ignore[attr-defined]
    assert member is not None
    extra = [
        (
            await _seed_document_with_chunk(
                db_session, organization=org, uploader=member, filename=f"d{n}.pdf", text="x"
            )
        )[0]
        for n in range(54)
    ]
    mapped_ids = [str(seeded["hr_doc"].id), *(str(doc.id) for doc in extra)]  # type: ignore[attr-defined]
    deleted_id = str(uuid4())  # a mapped document that no longer exists is dropped
    installation.config_json = {
        "channel_scopes": [
            {"channel_id": "C-BIG", "document_ids": [*mapped_ids, deleted_id]},
            {"channel_id": "C-GONE", "document_ids": [str(uuid4())]},
        ],
    }
    await db_session.commit()
    _qdrant_hits(org, (seeded["hr_doc"], seeded["hr_chunk"], "hr.pdf"))
    _inject_providers(monkeypatch, answer=_ANSWER)

    typed = " ".join(f"--document {uuid4()}" for _ in range(51))
    too_many = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event(f"Leave? {typed}", channel="C-OPEN"),
    )
    assert too_many.json()["ok"] is False
    assert too_many.json()["error"]["code"] == "too_many_documents"

    mapped = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?", channel="C-BIG"),
    )
    assert mapped.json()["ok"] is True, mapped.json()

    gone = await bot_client.post(
        "/api/v1/bots/slack/events",
        headers=_sync_bot_headers(),
        json=_slack_event("How much leave?", channel="C-GONE"),
    )
    assert gone.json()["ok"] is False
    assert gone.json()["error"]["code"] == "channel_sources_unavailable"

    rows = (await db_session.execute(select(AuditLog))).scalars().all()
    rejected = [row for row in rows if row.action == "bots.ask.rejected_scope"]
    assert sorted(row.metadata_json["error_code"] for row in rejected) == [
        "channel_sources_unavailable",
        "too_many_documents",
    ]
    requested = [row for row in rows if row.action == "bots.ask.requested"]
    assert [row.metadata_json["document_count"] for row in requested] == [55]


@pytest.mark.asyncio
async def test_slack_reinstall_keeps_channel_scope_settings(
    bot_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    org, admin, installation, seeded = await _mapped_setup(db_session)
    installation.config_json = {
        **installation.config_json,
        "require_channel_mapping": True,
        "allowed_scope_modes": ["collection"],
        "greeting": "dropped on reinstall, as before",
    }
    await db_session.commit()
    monkeypatch.setattr(settings, "bot_slack_client_id", "123.abc")
    monkeypatch.setattr(settings, "bot_slack_client_secret", SecretStr("client-secret"))
    FakeAsyncHttpClient.posts = []
    FakeAsyncHttpClient.response_json = {
        "ok": True,
        "access_token": "xoxb-reinstall",
        "scope": "app_mentions:read,chat:write",
        "team": {"id": "T-BOT", "name": "Bot Workspace"},
        "enterprise": None,
        "bot_user_id": "B-1",
        "app_id": "A-1",
    }
    monkeypatch.setattr("app.domains.bots.services.oauth.httpx.AsyncClient", FakeAsyncHttpClient)

    start = await bot_client.post(
        "/api/v1/admin/bots/slack/oauth/start",
        headers=_auth_headers(token=_admin_token(admin, org), organization_id=str(org.id)),
        json={},
    )
    assert start.status_code == 200
    callback = await bot_client.get(
        "/api/v1/bots/slack/oauth/callback",
        params={"state": start.json()["state"], "code": "oauth-code"},
    )
    assert callback.status_code == 200, callback.text

    await db_session.refresh(installation)
    config = installation.config_json
    assert config["oauth"]["installed_via"] == "slack_oauth_v2"
    assert config["require_channel_mapping"] is True
    assert config["allowed_scope_modes"] == ["collection"]
    assert config["channel_scopes"] == [
        {"channel_id": "C-HR", "collection_ids": [str(seeded["hr"].id)]}  # type: ignore[attr-defined]
    ]
    assert "greeting" not in config
